"""Local diagnostics with an intentionally closed, privacy-safe event schema.

Only predefined operation/state codes, numeric HTTP status, anonymous short local
job identifiers and timestamps are written. No exception messages, request
payloads, headers, prompts, filenames, URLs, paths or query strings are stored.
Logging is best-effort: disk failures must never affect generation or routing.
"""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import threading

OPERATIONS=frozenset('archive-jobs restore-jobs todo photo-batch photo-delete delete-completed grade-default grade-preset grade-save grade-continue profile-image profile-save clothes-add clothes-rename clothes-remove model-name model-style model-lipstick desktop-launcher corrected-frame talk-create talk-send talk-check voice-delete bridge-dry-run bridge-queue preview photo-copy carousel photo-top photo-cover upload job frame delete-job delete-ref settings templates open-desktop open-folder pause run retry connect disconnect probe voice recover-video'.split())
STATES=frozenset('ready needs_frame queued analyzing image video running preparing submitting pending paused uncertain error failed partial done review talk_review bridge_pending bridge_stopped bridge_finished bridge_unconfirmed bridge_queued bridge_sent bridge_running bridge_review_required bridge_failed bridge_blocked bridge_held bridge_finished removed unknown'.split())
CATEGORIES=frozenset({'lifecycle','api','job','variant'})
LEVELS=frozenset({'info','success','warning','error'})
ACTIONS=frozenset({'started','stopped','denied','unknown','state','removed'})|OPERATIONS
REASONS=frozenset({'validation','provider','timeout','io','internal','not-found','auth','waiting','interrupted','uncertain','capability','provider-rejected'})
KINDS=frozenset({'image','video','talk','other'})
_JOB_ID=re.compile(r'[0-9a-fA-F-]{16,64}\Z')
_SHORT_ID=re.compile(r'[0-9a-f]{12}\Z')
_TIME=re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z')


def _short_id(value):
    if not isinstance(value,str) or not _JOB_ID.fullmatch(value):return None
    return sha256(value.lower().encode('ascii')).hexdigest()[:12]


def _canonical(row):
    """Re-validate both freshly constructed and persisted records, dropping extras."""
    if not isinstance(row,dict):return None
    when=row.get('time'); category=row.get('type'); level=row.get('level'); action=row.get('action')
    if not isinstance(when,str) or not _TIME.fullmatch(when):return None
    if not all(isinstance(v,str) for v in (category,level,action)):return None
    if category not in CATEGORIES or level not in LEVELS or action not in ACTIONS:return None
    result=dict(time=when,type=category,level=level,action=action)
    code=row.get('http'); state=row.get('state'); reason=row.get('reason'); kind=row.get('kind'); job=row.get('job'); variant=row.get('variant')
    if type(code) is int and 100<=code<=599:result['http']=code
    if isinstance(state,str) and state in STATES:result['state']=state
    if isinstance(reason,str) and reason in REASONS:result['reason']=reason
    if isinstance(kind,str) and kind in KINDS:result['kind']=kind
    if isinstance(job,str) and _SHORT_ID.fullmatch(job):result['job']=job
    if type(variant) is int and 1<=variant<=1000:result['variant']=variant
    return result


def _level(state):
    if state in {'error','failed','bridge_failed','bridge_stopped','bridge_blocked'}:return 'error'
    if state=='done' or state=='bridge_finished':return 'success'
    if state in {'uncertain','paused','partial','bridge_unconfirmed','bridge_held','bridge_review_required'}:return 'warning'
    return 'info'


def public_operation(path,method):
    """Return only a known operation, never a request path or user input."""
    if not isinstance(path,str) or not path.startswith('/api/'):return None
    op=path[5:]
    if method=='DELETE':op='delete-'+op
    return op if op in OPERATIONS else 'unknown'


def error_reason(error):
    # Never inspect str(error), arguments, body or traceback; exceptions can carry secrets.
    if isinstance(error,TimeoutError):return 'timeout'
    if isinstance(error,OSError):return 'io'
    names={cls.__name__ for cls in type(error).__mro__}
    if 'SubmissionUncertain' in names:return 'uncertain'
    if 'AuthenticationError' in names:return 'auth'
    if 'CapabilityError' in names:return 'capability'
    if 'Rejected' in names:return 'provider-rejected'
    if 'MCPError' in names:return 'provider'
    if isinstance(error,ValueError):return 'validation'
    return 'internal'


class DiagnosticLog:
    def __init__(self,data,max_bytes=256*1024,rotations=2):
        self.directory=Path(data)/'diagnostics'
        self.max_bytes=max(512,min(int(max_bytes),1024*1024))
        self.rotations=max(1,min(int(rotations),4))
        self.lock=threading.RLock()
        self._previous=None

    def _file(self,index=0):
        return self.directory/('events.jsonl' if index==0 else f'events.{index}.jsonl')

    @staticmethod
    def _safe(path):
        return not path.is_symlink() and not getattr(path,'is_junction',lambda:False)()

    def _ensure(self):
        if not self._safe(self.directory):return False
        self.directory.mkdir(exist_ok=True)
        return self.directory.is_dir() and self._safe(self.directory) and all(self._safe(self._file(i)) for i in range(self.rotations+1))

    def _append(self,row):
        row=_canonical(row)
        if row is None:return
        try:
            with self.lock:
                if not self._ensure():return
                file=self._file()
                encoded=(json.dumps(row,ensure_ascii=True,separators=(',',':'))+'\n').encode('ascii')
                if file.exists() and file.stat().st_size+len(encoded)>self.max_bytes:
                    for i in range(self.rotations,0,-1):
                        old=self._file(i-1)
                        if old.is_file():old.replace(self._file(i))
                with file.open('ab') as stream:stream.write(encoded)
        except Exception:
            # Logging must not crash or prevent any user work, even if the drive is full.
            pass

    def event(self,category,action,level='info',**fields):
        row=dict(time=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),type=category,action=action,level=level)
        # Avoid letting field arguments override schema fields.
        for field in ('http','state','reason','kind','job','variant'):
            if field in fields:row[field]=fields[field]
        self._append(row)

    def api(self,op,status,reason=None):
        if not isinstance(op,str) or op not in OPERATIONS|{'unknown','denied'}:op='unknown'
        if type(status) is not int or not 100<=status<=599:return
        level='error' if status>=400 else 'success'
        if reason is None:reason='auth' if status==403 else 'not-found' if status==404 else None
        self.event('api',op,level,http=status,reason=reason)

    def observe(self,db,bridge_lookup=None):
        """Track persisted state transitions only; record no content fields.

        On first observation establish a baseline rather than flood the log with
        pre-existing jobs. The optional lookup may inspect only local bridge receipts.
        """
        try:
            current={}
            for group in ('jobs','talk_jobs'):
                for item in db.get(group,[]):
                    if not isinstance(item,dict):continue
                    jid=_short_id(item.get('id'))
                    if jid is None:continue
                    kind='talk' if group=='talk_jobs' else item.get('kind')
                    if not isinstance(kind,str) or kind not in KINDS:kind='other'
                    state=item.get('state')
                    if not isinstance(state,str) or state not in STATES:state='unknown'
                    if state=='bridge_pending' and bridge_lookup is not None:
                        bridge=bridge_lookup(item)
                        if isinstance(bridge,str) and bridge in STATES:state=bridge
                    current[('job',kind,jid,None)]=state
                    variants=item.get('variants',())
                    if isinstance(variants,list):
                        for v in variants:
                            if not isinstance(v,dict):continue
                            index=v.get('index');vstate=v.get('state')
                            if type(index) is not int or not 1<=index<=1000:continue
                            if not isinstance(vstate,str) or vstate not in STATES:vstate='unknown'
                            current[('variant',kind,jid,index)]=vstate
            with self.lock:
                previous=self._previous
                self._previous=current
                if previous is None:return
                for key,state in current.items():
                    if previous.get(key)==state:continue
                    category,kind,job,index=key
                    self.event(category,'state',_level(state),state=state,kind=kind,job=job,variant=index)
                for key in previous.keys()-current.keys():
                    category,kind,job,index=key
                    if category=='job':self.event('job','removed',kind=kind,job=job,state='removed')
        except Exception:pass

    def recent(self,limit=300):
        limit=max(1,min(int(limit),500)); records=[]
        try:
            with self.lock:
                if not self.directory.is_dir() or not self._safe(self.directory):return records
                for i in range(self.rotations,-1,-1):
                    file=self._file(i)
                    if not self._safe(file) or not file.is_file():continue
                    # Bounded reads even if another tool manually replaced a log.
                    with file.open('rb') as stream:
                        size=file.stat().st_size
                        if size>self.max_bytes:stream.seek(size-self.max_bytes);stream.readline()
                        for line in stream:
                            if len(line)>1024:continue
                            try:row=_canonical(json.loads(line))
                            except (ValueError,TypeError,UnicodeError):continue
                            if row is not None:records.append(row)
                return records[-limit:][::-1]
        except Exception:return records[-limit:][::-1]
