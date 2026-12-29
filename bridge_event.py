"""Optional owner-authorized notification for one newly staged video batch."""
import json
import re
import threading
import time
from pathlib import Path

FUNCTION = 'reelStudioApiQueueBatch'
FUNCTION_P2 = 'reelStudioApiQueueBatchP2'
PROFILES = {'main','p2'}
P2_DISABLED = 'Druh\u00fd profil zatia\u013e nie je overen\u00fd. D\u00e1vka sa neprepla na hlavn\u00fd profil.'
DEPLOYMENT_ID = re.compile(r'AKfy[a-zA-Z0-9_-]{20,200}')
BATCH_ID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
BACKOFF = (2, 4, 8, 15, 25)
RETRYABLE = {'awaiting_drive', 'busy'}
FINAL = {'queued', 'sent', 'review_required', 'paused', 'quota'}
MESSAGES = {
    'awaiting_drive': ('\u010cak\u00e1m na synchroniz\u00e1ciu tohto videa na Disk Google', ''),
    'busy': ('Google pr\u00e1ve sprac\u00fava in\u00fa po\u017eiadavku', ''),
    'queued': ('Google prijal d\u00e1vku; odoslanie e-mailu zatia\u013e nie je potvrden\u00e9', ''),
    'sent': ('Google odoslal sp\u00fa\u0161\u0165ac\u00ed e-mail do ChatGPT', ''),
    'review_required': ('Priame odovzdanie vy\u017eaduje kontrolu',
                         'Google ozna\u010dil d\u00e1vku na kontrolu. Neodosielaj ju znova.'),
    'paused': ('Google pozastavil odovzdanie', 'Over nastavenie d\u00e1vky v Google tabu\u013eke.'),
    'quota': ('Priame odovzdanie \u010dak\u00e1 na kv\u00f3tu Google', ''),
    'fallback': ('Bez potvrdenia priameho odovzdania \u00b7 p\u00f4vodn\u00e1 kontrola pokra\u010duje', ''),
}


def deployment(data, profile='main'):
    """Return only a ready deployment; P2 never falls back to main."""
    if profile not in PROFILES:
        return None
    try:
        p = Path(data)/'google-event.json'
        if p.stat().st_size>2048:
            return None
        cfg = json.loads(p.read_bytes())
        key = cfg.get('deployment_id')
        if (cfg.get('enabled') is True and isinstance(key, str) and DEPLOYMENT_ID.fullmatch(key)
                and (profile=='main' or cfg.get('profile2_verified') is True)):
            return key
    except (OSError,ValueError,TypeError,AttributeError):
        pass
    return None


def invoke(key, bid):
    from google_bridge_transport import call
    return call(key, FUNCTION, bid)


def invoke_p2(key,bid):
    from google_bridge_transport import call
    return call(key,FUNCTION_P2,bid)


def dispatch(key, bid, current, report, *, invoke_once=None, sleep=time.sleep, backoff=BACKOFF):
    """Only explicit busy/drive-wait statuses permit another call on this UUID."""
    if not isinstance(bid, str) or not BATCH_ID.fullmatch(bid):
        return
    call = invoke if invoke_once is None else invoke_once
    for attempt in range(len(backoff)+1):
        if not current():
            return
        try:
            result = call(key,bid)
            state = result.get('state') if isinstance(result,dict) else None
            if not isinstance(state,str):
                state = None
        except Exception:
            # Delivery may already have happened. Use the existing deduped fallback.
            state = None
        if state in FINAL:
            report(state)
            return
        if state not in RETRYABLE or attempt==len(backoff):
            report('fallback')
            return
        report(state)
        sleep(backoff[attempt])


def schedule(data, bid, current, report, profile='main'):
    key = deployment(data,profile)
    if not key or not isinstance(bid,str) or not BATCH_ID.fullmatch(bid):
        return False
    def still_current():
        return (profile=='main' or deployment(data,profile)==key) and current()
    try:
        threading.Thread(
            target=dispatch,args=(key,bid,still_current,report),
            kwargs={'invoke_once':None if profile=='main' else invoke_p2},
            name='reelstudio-bridge-event',daemon=True
        ).start()
    except RuntimeError:
        # Keep the original poll path available if the local worker couldn't start.
        return False
    return True
