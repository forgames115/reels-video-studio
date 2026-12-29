"""Read-only cloud status overlay for an already submitted ReelStudio batch."""
import argparse
import contextlib
import datetime
import json
import math
import os
import re
import time
import uuid
from pathlib import Path

ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\Z")
STATES = {
    'pending': ('bridge_pending', '\u010cak\u00e1 na prevzatie v Google', ''),
    'queued': ('bridge_pending', 'Google prijal d\u00e1vku; odoslanie e-mailu zatia\u013e nie je potvrden\u00e9', ''),
    'sent': ('bridge_pending', 'E-mail odoslan\u00fd; ChatGPT e\u0161te nepotvrdil generovanie', ''),
    'running': ('bridge_pending', 'Higgsfield potvrdil generovanie videa', ''),
    'held': ('bridge_stopped', 'Pozastaven\u00e9 v cloude', 'Cloud pozastavil spracovanie. D\u00e1vka sa automaticky neopakuje.'),
    'blocked': ('bridge_stopped','Odmietnuté pre citlivý obsah','Poskytovateľ odmietol výsledok pre citlivý obsah. Konkrétny záber ani slovo neuviedol. Dávka sa neopakuje.'),
    'failed': ('bridge_stopped', 'Chyba v cloude', 'Cloud nahl\u00e1sil chybu. D\u00e1vka je zastaven\u00e1; podrobnosti s\u00fa v tabu\u013eke.'),
    'review_required': ('bridge_stopped', 'Zastaven\u00e9 pri odovzdan\u00ed', 'Most\u00edk nahl\u00e1sil chybu. D\u00e1vka sa automaticky neopakuje.'),
    'finished': ('bridge_finished', 'Hotovo v Google tabu\u013eke', ''),
}
_book_id=os.environ.get('REELSTUDIO_GOOGLE_SHEET_ID','').strip()
_book_gid=os.environ.get('REELSTUDIO_GOOGLE_SHEET_GID','0').strip()
BOOK=('https://docs.google.com/spreadsheets/d/'+_book_id+'/edit#gid='+_book_gid) if re.fullmatch(r'[A-Za-z0-9_-]{20,}',_book_id) and _book_gid.isdigit() else ''
TERMINAL={'held','blocked','failed','review_required','finished'}
RANK={'pending':0,'queued':1,'sent':2,'running':3}
TIMED_STATES={'running','finished'}
DIRECT_STALE=600


def _valid_row(row):
    return type(row) is int and 6<=row<=105


def _timestamp(value):
    return type(value) in (float,int) and math.isfinite(value) and value>0


def read(data, bid):
    if not isinstance(bid, str) or not ID.fullmatch(bid):
        return {}
    p = data/'bridge-status'/(bid+'.json')
    try:
        if p.stat().st_size>2048:
            return {}
        obj=json.loads(p.read_bytes())
        status=obj['status']
        row=obj.get('row')
        if (obj['id']==bid and isinstance(status,str) and status in STATES
                and (row is None or _valid_row(row))
                and (status not in TIMED_STATES or _valid_row(row))
                and _timestamp(obj.get('checked_at'))
                and ('observed_at' not in obj or _timestamp(obj['observed_at']))):
            return obj
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        pass
    return {}


@contextlib.contextmanager
def _exclusive(dest,bid):
    """Reuse per-ID OS locks so the legacy CLI and this worker cannot race."""
    with (dest/(bid+'.lock')).open('a+b') as fd:
        fd.seek(0,os.SEEK_END)
        if not fd.tell():
            fd.write(b'\0')
            fd.flush()
        fd.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(fd.fileno(),msvcrt.LK_LOCK,1)
            try: yield
            finally:
                fd.seek(0)
                msvcrt.locking(fd.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            fcntl.flock(fd.fileno(),fcntl.LOCK_EX)
            try: yield
            finally: fcntl.flock(fd.fileno(),fcntl.LOCK_UN)


def _record(data, bid, status, row, now, source, observed=None):
    if not isinstance(bid,str) or not ID.fullmatch(bid) or status not in STATES:
        return None
    if row is not None and not _valid_row(row) or status in TIMED_STATES and not _valid_row(row):
        return None
    dest=data/'bridge-status'
    dest.mkdir(exist_ok=True)
    with _exclusive(dest,bid):
        prev=read(data,bid)
        old_state=prev.get('status')
        if old_state in TERMINAL and not (source=='manual' and old_state in ('failed','held','review_required')
                and status in ('running','finished','blocked') and prev.get('row') in (None,row)):
            return None
        if status in RANK and RANK[status]<RANK.get(old_state,-1):
            # A temporary loss of the live row must not refresh a stronger state.
            return None
        old_observed=prev.get('observed_at')
        if _timestamp(old_observed) and observed is not None and observed<old_observed:
            return None
        if source=='legacy' and prev.get('source')=='direct' and status not in TERMINAL and now-prev['checked_at']<=DIRECT_STALE:
            return None
        obj=dict(id=bid,status=status,row=row,checked_at=now,source=source)
        if observed is not None: obj['observed_at']=observed
        tmp=dest/(bid+'.'+uuid.uuid4().hex+'.tmp')
        tmp.write_text(json.dumps(obj),encoding='utf-8')
        try: os.replace(tmp,dest/(bid+'.json'))
        finally: tmp.unlink(missing_ok=True)
        return status if old_state!=status else None


def record_response(data,bid,response,now=None):
    """Only keep validated scalar metadata from a fresh owner-only response."""
    now=time.time() if now is None else now
    if not isinstance(response,dict) or set(response)-{'state','row','observed_at'}:
        return None
    status=response.get('state')
    if not isinstance(status,str) or status not in STATES:
        return None
    row=response.get('row')
    # These are fresh claim/dispatch receipts, not proof of generation.
    raw_ts=None if status in ('pending','queued','sent') else response.get('observed_at')
    observed=None
    if raw_ts is not None:
        if not isinstance(raw_ts,str) or len(raw_ts)>40:
            return None
        try:
            dt=datetime.datetime.fromisoformat(raw_ts.replace('Z','+00:00'))
            if dt.tzinfo is None: return None
            observed=dt.timestamp()
        except (ValueError,OverflowError,OSError):
            return None
        if not _timestamp(observed) or observed>now+90 or observed<now-DIRECT_STALE:
            return None
    if status in TIMED_STATES and observed is None:
        return None
    return _record(data,bid,status,row,now,'direct',observed)


def visible_job(data, job, now=None):
    if job.get('state') in ('error','partial','uncertain'):
        error=job.get('error','')
        if 'generativelanguage.googleapis.com' in error and 'HTTP 503' in error:
            error='Gemini je do\u010dasne nedostupn\u00e9 (HTTP 503). Spracovanie sa zastavilo.'
        return dict(job,stage='Spracovanie sa zastavilo',error=error)
    if job.get('kind')!='video' or job.get('state')!='bridge_pending':
        return job
    bid=job.get('bridge_batch_id')
    now=time.time() if now is None else now
    record=read(data,bid)
    since=job.get('bridge_queued_at') or now
    if not record:
        try:
            from bridge_batch import DRIVE
            p=DRIVE/(str(bid)+'.status.json')
            if isinstance(bid,str) and ID.fullmatch(bid) and p.stat().st_size<=2048:
                receipt=json.loads(p.read_bytes())
                if receipt.get('id')==bid and receipt.get('state')=='review_required':
                    state,stage,error=STATES['review_required']
                    return dict(job,state=state,stage=stage,error=error,bridge_sheet_url=BOOK)
        except (OSError,ValueError,TypeError,AttributeError):
            pass
    last=record.get('status')
    provider_status=last
    checked_at=record.get('checked_at')
    if record:
        state,stage,error=STATES[provider_status]
        row=record.get('row')
        url=BOOK+'&range=U'+str(row)+':Z'+str(row) if _valid_row(row) else BOOK
    else:
        state,stage,error=job['state'],job['stage'],job['error']
        url=BOOK
    stale=(now-since>900 if not record else
           now-min(checked_at,record.get('observed_at',checked_at))>(DIRECT_STALE if record.get('source')=='direct' else 2700))
    if state=='bridge_pending' and stale:
        state='bridge_unconfirmed'
        stage='Chýba nové potvrdenie'
        error='Konečný výsledok nie je potvrdený. '+(job.get('sync_issue') or 'Zdroj neposkytol novší stav.')+' Neposielaj dávku znova.'
        provider_status=None
    closed=state=='bridge_stopped'
    finished=state=='bridge_finished'
    vs=[dict(v,state='done' if finished else 'error',error=error) for v in job['variants']] if closed or finished else job['variants']
    if state=='bridge_unconfirmed':
        vs=[dict(v,state='bridge_unconfirmed') if v.get('state') in ('bridge_pending','pending','running') else v for v in vs]
    elif state=='bridge_pending' and last=='running':
        vs=[dict(v,state='running') if v.get('state')=='bridge_pending' else v for v in vs]
    return dict(job,state=state,stage=stage,error=error,variants=vs,
        progress=100 if finished else job['progress'],bridge_sheet_url=url,
        bridge_provider_status=provider_status,bridge_checked_at=checked_at,
        last_cloud_stage=STATES[last][1] if last else job.get('stage',''),
        last_cloud_time=record.get('observed_at') or checked_at or job.get('bridge_queued_at'),
        cloud_row=record.get('row'),cloud_source=record.get('source'))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--pending',action='store_true')
    parser.add_argument('--record',nargs=3,metavar=('UUID','STATUS','ROW'))
    args=parser.parse_args()
    data=Path(__file__).parent/'data'
    jobs=json.loads((data/'studio.json').read_bytes())['jobs']
    pending={j['bridge_batch_id']:j for j in jobs if j.get('kind')=='video' and j.get('state')=='bridge_pending'
             and isinstance(j.get('bridge_batch_id'),str) and ID.fullmatch(j['bridge_batch_id'])}
    if args.pending:
        print(json.dumps([bid for bid in pending if read(data,bid).get('status') not in TERMINAL]))
    elif args.record:
        bid,status,row=args.record
        row=int(row)
        if bid not in pending or status not in {'running','held','blocked','failed','finished'} or not _valid_row(row):
            parser.error('No matching submitted local job or unrecognized status.')
        if read(data,bid).get('status') in TERMINAL:
            print('Terminal status already present; no change.')
            return
        _record(data,bid,status,row,time.time(),'legacy')
        print('Status stored: '+status)
    else:
        parser.error('Specify --pending or --record.')


if __name__=='__main__':
    main()
