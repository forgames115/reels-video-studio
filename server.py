import json, mimetypes, os, re, secrets, threading, webbrowser, sys
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit,parse_qs
from engine import Engine,check
from mcp_client import MCPError
from diagnostic_log import public_operation,error_reason

ROOT=Path(__file__).resolve().parent
TOKEN=secrets.token_urlsafe(32)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def reply(self,payload,status=200,typ='application/json; charset=utf-8'):
        self._diagnostic_status=status
        raw=payload if isinstance(payload,bytes) else json.dumps(payload,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type',typ)
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Length',str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def media(self,path):
        size=path.stat().st_size
        lo,hi=0,size-1
        part=self.headers.get('Range')
        if part:
            m=re.fullmatch(r'bytes=(\d*)-(\d*)',part)
            if not m: return self.reply({},416)
            if m[1]: lo=int(m[1])
            elif m[2]: lo=max(0,size-int(m[2]))
            if m[1] and m[2]: hi=min(hi,int(m[2]))
            if lo>hi: return self.reply({},416)
        self.send_response(206 if part else 200)
        if part: self.send_header('Content-Range',f'bytes {lo}-{hi}/{size}')
        self.send_header('Accept-Ranges','bytes')
        self.send_header('Content-Type',mimetypes.guess_type(str(path))[0])
        self.send_header('Content-Length',str(hi-lo+1))
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.end_headers()
        with path.open('rb') as f:
            f.seek(lo)
            while lo<=hi:
                chunk=f.read(min(hi-lo+1,262144))
                if not chunk: break
                self.wfile.write(chunk)
                lo+=len(chunk)

    def handle_api(self):
        e=self.server.engine
        host='127.0.0.1:'+str(self.server.server_port)
        if self.headers.get('Host')!=host: return self.reply({},403)
        url=urlsplit(self.path)
        q=parse_qs(url.query)
        d={k:v[0] for k,v in q.items()}
        path=url.path
        if self.command=='GET':
            if path in ['/favicon.ico','/favicon.png','/favicon.svg']:
                file=ROOT/path[1:]
                typ={'.ico':'image/x-icon','.png':'image/png','.svg':'image/svg+xml'}[file.suffix]
                return self.reply(file.read_bytes(),200,typ)
            if path in ['/','/index.html','/style.css','/app.js','/diagnostic_log.js','/diagnostic_log.css','/todo.css','/todo_ui.js']:
                file=ROOT/('index.html' if path=='/' else path[1:])
                raw=file.read_bytes()
                if file.suffix=='.html': raw=raw.replace(b'__CSRF_TOKEN__',TOKEN.encode())
                return self.reply(raw,200,{'.html':'text/html','.js':'text/javascript','.css':'text/css'}[file.suffix]+'; charset=utf-8')
            if path=='/oauth/callback':
                e.hf.finish_login(q)
                e.probe()
                return self.reply('Prihlásenie dokončené. Vráť sa do ReelStudio.'.encode(),200,'text/plain; charset=utf-8')
            if path.startswith('/files/') and path in e.db['assets']: return self.media(e.path(path))
            if path=='/api/state':
                with e.lock: return self.reply(dict(e.state(),csrf=TOKEN))
            if path=='/api/diagnostics': return self.reply(e.connection)
            if path=='/api/diagnostic-log':
                # Unlike public app state, the local diagnostic history requires the UI token.
                if self.headers.get('Origin','http://'+host)!='http://'+host or self.headers.get('X-ReelStudio-Token')!=TOKEN:
                    return self.reply({},403)
                return self.reply({'entries':e.diagnostic_log.recent()})
            if path=='/api/todo':
                if self.headers.get('Origin','http://'+host)!='http://'+host or self.headers.get('X-ReelStudio-Token')!=TOKEN:return self.reply({},403)
                from todo_store import for_root
                return self.reply(for_root(ROOT).read())
            return self.reply({},404)
        if self.headers.get('Origin','http://'+host)!='http://'+host or self.headers.get('X-ReelStudio-Token')!=TOKEN: return self.reply({'error':'Obnov stránku.'},403)
        self._diagnostic_operation=public_operation(path,self.command)
        check(path.startswith('/api/'))
        op=path[5:]
        b=None
        if self.command=='DELETE': op='delete-'+op
        else:
            size=int(self.headers.get('Content-Length',0))
            check(0<=size<=(96 if op=="grade-save" else 512 if op=='upload' and d.get('kind')=='video' else 32 if op in ['upload','frame','clothes-add','profile-image','voice'] else 1)*1048576,'Príliš veľký súbor.')
            body=self.rfile.read(size)
            check(len(body)==size)
            if op in ('grade-save','frame','upload','clothes-add','profile-image','voice'): b=body
            else: d=json.loads(body or b'{}')
        if self.command=='POST' and op=='todo':
            from todo_store import for_root
            return self.reply(for_root(ROOT).change(d))
        if op in ['connect','disconnect','probe']:
            check(not e.active and not e.talk_poll,'Spracovanie stále beží.')
            if op=='connect': return self.reply({'url':e.hf.start_login()})
            if op=='probe': return self.reply(e.probe())
            e.hf.disconnect()
            e.connection=e.hf.get_status()
            return self.reply({})
        if op=='voice':
            import talk
            return self.reply(talk.voice(e,d,b))
        if op=='recover-video':
            import recovery
            return self.reply(recovery.recover(e,d))
        with e.lock: self.reply(e.change(op,d,b))

    def do_GET(self):
        self._diagnostic_operation=None
        self._diagnostic_status=None
        self._diagnostic_reason=None
        try: self.handle_api()
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError): pass
        except (ValueError,MCPError) as err:
            self._diagnostic_reason=error_reason(err)
            self.reply({'error':str(err)[:300]},400)
        except Exception as err:
            self._diagnostic_reason=error_reason(err)
            self.reply({'error':'Chyba spracovania - '+type(err).__name__},500)
        finally:
            if self._diagnostic_operation is not None and self._diagnostic_status is not None:
                diagnostic=getattr(self.server.engine,'diagnostic_log',None)
                if diagnostic is not None:
                    diagnostic.api(self._diagnostic_operation,self._diagnostic_status,self._diagnostic_reason)
    do_POST=do_DELETE=do_GET

if __name__=='__main__':
    server=ThreadingHTTPServer(('127.0.0.1',8765),Handler)
    e=server.engine=Engine(ROOT)
    e.diagnostic_log.event('lifecycle','started')
    import bridge_status_sync
    status_worker=bridge_status_sync.start(e)
    if e.connection['connected']: threading.Thread(target=e.probe,daemon=True).start()
    url='http://127.0.0.1:8765/'
    print('ReelStudio 2.10.55',url,' | Nezatvaraj pocas spracovania.')
    if '--no-browser' not in sys.argv: threading.Timer(.5,webbrowser.open,args=[url]).start()
    try: server.serve_forever()
    finally:
        status_worker.close()
        e.diagnostic_log.event('lifecycle','stopped')

