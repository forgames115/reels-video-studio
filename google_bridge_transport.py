"""ReelStudio owner-only Google authorization, separate from the live workflow."""
import http.server
import os
import json
import re
import secrets
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs,urlsplit

from secure_store import SecretStore

ROOT=Path(__file__).resolve().parent
PROJECT=os.environ.get('REELSTUDIO_GOOGLE_PROJECT','').strip()
OWNER=os.environ.get('REELSTUDIO_GOOGLE_OWNER','').strip().lower()
PORT=8766
SCOPES=['https://www.googleapis.com/auth/'+s for s in (
    'script.scriptapp','script.send_mail','script.external_request','script.container.ui',
    'userinfo.email','spreadsheets.currentonly','drive.readonly')]
FUNCTIONS={'reelStudioApiPreflight':0,'reelStudioApiStatus':1,'reelStudioApiDispatch':1,'reelStudioApiQueueBatch':1,'reelStudioApiQueueBatchP2':1}
UUID=re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')

def _store():
    return SecretStore(ROOT/'data'/'google-bridge.bin')

def _libraries():
    sys.path.insert(0,str(ROOT/'.google_bridge_deps'))
    import google_auth_oauthlib.flow
    return google_auth_oauthlib.flow

def _desktop(box):
    c=box.get('desktop',{})
    if (not PROJECT or not OWNER or not os.environ.get('REELSTUDIO_GOOGLE_CLIENT_PREFIX') or c.get('project_id')!=PROJECT or not str(c.get('client_id','')).startswith(os.environ['REELSTUDIO_GOOGLE_CLIENT_PREFIX']+'-') or
        not str(c.get('client_id','')).endswith('.apps.googleusercontent.com') or
        c.get('auth_uri')!='https://accounts.google.com/o/oauth2/auth' or
        c.get('token_uri')!='https://oauth2.googleapis.com/token' or not c.get('client_secret')):
        raise RuntimeError('No verified ReelStudio desktop client.')
    return c

class ScopeNotGranted(RuntimeError):
    pass


def _check_scopes(token):
    scope=token.get('scope')
    if isinstance(scope,str): scope=scope.split()
    if not isinstance(scope,(list,tuple)) or not all(isinstance(v,str) for v in scope):
        raise ScopeNotGranted('Google did not report granted scopes.')
    granted=set(scope)
    expected=set(SCOPES)
    if not expected.issubset(granted) or granted-expected-{'openid'}:
        raise ScopeNotGranted('Google returned unexpected or incomplete scopes.')


def _exchange_token(flow, code):
    try:
        token=flow.fetch_token(code=code,timeout=30,allow_redirects=False)
    except Warning as warning:
        # Google may return "openid" in addition to the requested email scope.
        # Only accept a verified token response containing every required scope.
        token=getattr(warning,'token',None)
        if not isinstance(token,dict) or not getattr(warning,'new_scope',None):
            raise
        _check_scopes(token)
        flow.oauth2session.token=token
    _check_scopes(token)
    return flow.credentials


def login():
    box=_store()
    flow=_libraries().Flow.from_client_config({'installed':_desktop(box)},SCOPES,autogenerate_code_verifier=True)
    addr='http://127.0.0.1:'+str(PORT)
    flow.redirect_uri=addr+'/callback'
    login_url, state=flow.authorization_url(access_type='offline',prompt='consent',login_hint=OWNER)
    result={'done':False,'success':False}
    callback_lock=threading.Lock()
    class Handler(http.server.BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(8)
            super().setup()

        def log_message(self,*args): pass
        def do_GET(self):
            if self.headers.get('Host')!='127.0.0.1:'+str(PORT): return self.send_error(403)
            u=urlsplit(self.path)
            if u.path=='/start':
                self.send_response(303)
                self.send_header('Location',login_url)
                self.send_header('Cache-Control','no-store')
                self.send_header('Content-Length','0')
                self.end_headers()
                return
            if u.path!='/callback': return self.send_error(404)
            q=parse_qs(u.query)
            if len(q.get('state',[]))!=1 or not secrets.compare_digest(q['state'][0],state): return self.send_error(403)
            with callback_lock:
                if result['done']: return self.send_error(410)
                return self.finish_login(q)

        def finish_login(self,q):
            # PKCE is performed by Google's maintained OAuth library.
            ok=False
            stage='consent'
            try:
                if len(q.get('code',[]))!=1 or q.get('error'):
                    raise RuntimeError('No consent code.')
                stage='exchange'
                credentials=_exchange_token(flow,q['code'][0])
                stage='profile'
                import requests
                profile_response=requests.get(
                    'https://www.googleapis.com/oauth2/v2/userinfo',
                    headers={'Authorization':'Bearer '+credentials.token},
                    timeout=15, allow_redirects=False)
                if profile_response.status_code!=200: raise RuntimeError('Profile unavailable.')
                profile=profile_response.json()
                stage='owner'
                if profile.get('email','').lower()!=OWNER or profile.get('verified_email') is not True:
                    raise RuntimeError('Wrong account.')
                stage='refresh'
                if not credentials.refresh_token: raise RuntimeError('No refresh token.')
                stage='store'
                box.set('authorization',json.loads(credentials.to_json()))
                ok=True
            except ScopeNotGranted:
                stage='scopes'
                print('Google authorization failed at scopes.',flush=True)
            except Exception as exc:
                kind=type(exc).__name__
                print('Google authorization failed at '+stage+' ('+kind+').',flush=True)
            self.send_response(200 if ok else 400)
            self.send_header('Content-Type','text/plain; charset=utf-8')
            self.send_header('Cache-Control','no-store'); self.end_headers()
            try:
                public_error={
                    'consent':'Google did not send consent.',
                    'exchange':'Google could not exchange the authorization.',
                    'scopes':'Google did not grant all requested permissions.',
                    'profile':'Google account verification failed.',
                    'owner':'This is not the ReelStudio testing account.',
                    'refresh':'Google did not grant offline access.',
                    'store':'Windows could not save the authorization.'
                }
                msg='Google authorization stored. You can close this tab.' if ok else public_error[stage]
                self.wfile.write(('ReelStudio: '+msg).encode())
            finally:
                result.update(done=True,success=ok)
    with http.server.ThreadingHTTPServer(('127.0.0.1',PORT),Handler) as server:
        server.timeout=2
        print('Local authorization page is ready: '+addr+'/start',flush=True)
        end=time.monotonic()+1800
        while not result['done'] and time.monotonic()<end: server.handle_request()
    print('Google authorization saved.' if result['success'] else ('Google authorization incomplete.' if result['done'] else 'Google authorization page expired before a confirmed callback.'),flush=True)
    return 0 if result['success'] else 2

def _authorized(bounded):
    _libraries()
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from providers import request
    box=_store()
    auth=box.get('authorization')
    if not auth: raise RuntimeError('Authorize the ReelStudio desktop bridge first.')
    credential=Credentials.from_authorized_user_info(auth,SCOPES)
    if not credential.valid:
        class EventRefresh(Request):
            def __call__(self,*args,**kwargs):
                kwargs['timeout']=15
                return super().__call__(*args,**kwargs)
        credential.refresh(EventRefresh() if bounded else Request())
    return credential

def sheet_stops():
    """Only read status and matching batch identifiers, never prompts or links."""
    import bridge_batch
    credential=_authorized(True)
    import requests
    url='https://sheets.googleapis.com/v4/spreadsheets/'+bridge_batch.BOOK+'/values:batchGet'
    r=requests.get(url,params=[('ranges','Reels!U6:U105'),('ranges','Reels!Z6:Z105')],
                   headers={'Authorization':'Bearer '+credential.token},timeout=(6,12),allow_redirects=False)
    if r.status_code!=200:raise RuntimeError('Sheets '+str(r.status_code))
    first,second=r.json()['valueRanges']
    return parse_stops(first.get('values',[]),second.get('values',[]))


def parse_stops(reasons,ids):
    import unicodedata
    from collections import Counter
    keys=[row[0] if isinstance(row,list) and row and isinstance(row[0],str) else '' for row in ids[:100]]
    counts=Counter(keys)
    matches={}
    for i,bid in enumerate(keys):
        if not UUID.fullmatch(bid) or counts[bid]!=1 or i>=len(reasons):continue
        row=reasons[i]
        if not isinstance(row,list) or not row or not isinstance(row[0],str):continue
        msg=' '.join(unicodedata.normalize('NFKD',row[0]).encode('ascii','ignore').decode().casefold().split())
        if len(msg)>400:continue
        if re.fullmatch(r'(?:zastavene: )?(?:higgsfield oznacil vysledok (?:ako|za) citlivy(?: obsah)?|poskytovatel odmietol vysledok pre citlivy obsah)\.?(?: (?:job sa neopakuje|bez opakovania)\.?)?',msg):
            matches[bid]={'state':'blocked','row':i+6}
        elif msg.startswith(('zastavene: ','chyba: ')):
            matches[bid]={'state':'failed','row':i+6}
    return matches


def call(deployment_id,func,batch_id=None):
    if not isinstance(deployment_id,str) or not re.fullmatch(r'AKfy[a-zA-Z0-9_-]{20,200}',deployment_id):
        raise ValueError('Invalid deployment ID.')
    if func not in FUNCTIONS or (FUNCTIONS[func]==1 and not (isinstance(batch_id,str) and UUID.fullmatch(batch_id))) or (FUNCTIONS[func]==0 and batch_id is not None):
        raise ValueError('Invalid ReelStudio operation.')
    is_status=func=='reelStudioApiStatus'
    is_event=func in ('reelStudioApiQueueBatch','reelStudioApiQueueBatchP2')
    bounded=is_event or is_status
    credential=_authorized(bounded)
    from providers import request
    payload={'function':func,'parameters':[] if batch_id is None else [batch_id],'devMode':False}
    url='https://script.googleapis.com/v1/scripts/'+deployment_id+':run'
    headers={'Authorization':'Bearer '+credential.token}
    if bounded:
        import requests
        response=requests.post(url,json=payload,headers=headers,timeout=(8,18 if is_status else 40),allow_redirects=False)
        if response.status_code!=200:
            raise RuntimeError('Google did not confirm the requested bridge operation.')
        reply=response.json()
    else:
        reply=request(url,payload,headers)
    if reply.get('error') or not reply.get('done'):
        raise RuntimeError('Google did not confirm the requested bridge operation.')
    result=(reply.get('response') or {}).get('result')
    if not isinstance(result,dict):
        raise RuntimeError('Google did not return a ReelStudio status.')
    return result

if __name__=='__main__':
    if sys.argv[1:]==['authorize']: raise SystemExit(login())
    raise SystemExit('Use: python google_bridge_transport.py authorize')
