"""Cloud video status only: one local worker, zero idle network calls."""
import threading
import time
from collections import Counter

import bridge_event
import bridge_status

INTERVAL=75.0
FUNCTION='reelStudioApiStatus'


def invoke(deployment_id, bid):
    from google_bridge_transport import call
    return call(deployment_id,FUNCTION,bid)


def pending(engine):
    """Call under Engine.lock; treat duplicate pending IDs as ambiguous."""
    ids=[]
    for job in engine.db['jobs']:
        bid=job.get('bridge_batch_id')
        if job.get('kind')=='video' and job.get('state')=='bridge_pending' and isinstance(bid,str) and bridge_status.ID.fullmatch(bid):
            ids.append(bid)
    return [bid for bid,count in Counter(ids).items()
            if count==1 and bridge_status.read(engine.data,bid).get('status') not in bridge_status.TERMINAL]


class StatusSync:
    def __init__(self,engine,*,interval=INTERVAL,caller=None,clock=time.monotonic):
        self.engine=engine
        self.interval=interval
        self.caller=invoke if caller is None else caller
        self.clock=clock
        self.wake=threading.Event()
        self.closed=threading.Event()
        self.due={}
        self.sheet_due=0
        self.stops={}
        self.sheet_issue=''

    def tick(self):
        """One read per due UUID; no lock is held during network activity."""
        engine=self.engine
        key=bridge_event.deployment(engine.data)
        if not key:
            return self.interval
        with engine.lock:
            todo=pending(engine)
        self.due={bid:due for bid,due in self.due.items() if bid in todo}
        for bid in todo:
            if self.closed.is_set():
                break
            now=self.clock()
            if self.due.get(bid,0)>now:
                continue
            with engine.lock:
                if bid not in pending(engine):
                    continue
            try:
                issue=''
                try:status=self.caller(key,bid)
                except Exception:
                    status={}
                    issue='Google neodpovedal na kontrolu stavu.'
                with engine.lock:
                    if bid not in pending(engine):continue
                    changed=bridge_status.record_response(engine.data,bid,status)
                    record=bridge_status.read(engine.data,bid)
                # A stale or weaker dispatch receipt is not a new generation result.
                fallback=None
                if self.caller is invoke and record.get('status') not in bridge_status.TERMINAL:
                    if now>=self.sheet_due:
                        self.sheet_due=now+65
                        self.stops={}
                        try:
                            from google_bridge_transport import sheet_stops
                            self.stops=sheet_stops()
                            self.sheet_issue=''
                        except Exception:
                            self.sheet_issue='Dôvod v tabuľke sa nepodarilo overiť priamo. Otvor stav v tabuľke.'
                    fallback=self.stops.get(bid)
                    if fallback and record.get('row') not in (None,fallback['row']):fallback=None
                    if not fallback and not changed:
                        issue=' '.join(x for x in (issue,self.sheet_issue) if x)
                with engine.lock:
                    if bid in pending(engine) or changed:
                        if fallback and bid in pending(engine):
                            changed=bridge_status._record(engine.data,bid,fallback['state'],fallback['row'],time.time(),'sheet') or changed
                        for j in engine.db['jobs']:
                            if j.get('bridge_batch_id')==bid:
                                j['sync_issue']='' if changed else issue
                        if changed:
                            notice=bridge_status.STATES[changed][1]
                            for job in engine.db['jobs']:
                                if job.get('bridge_batch_id')==bid and job.get('state')=='bridge_pending' and job.get('kind')=='video':
                                    job['events'].append(dict(time=time.strftime('%H:%M:%S'),message=notice))
                                    engine.save()
                                    break
            except Exception:
                # Read failure: keep previously confirmed state until it ages to
                # unknown. Never trigger a submission or use a cached guess.
                pass
            finally:
                self.due[bid]=self.clock()+self.interval
        now=self.clock()
        return max(.5,min((self.due.get(bid,now+self.interval)-now for bid in todo),default=self.interval))

    def run(self):
        while not self.closed.is_set():
            self.wake.clear()
            delay=self.tick()
            self.wake.wait(delay)

    def close(self):
        self.closed.set()
        self.wake.set()


def start(engine):
    with engine.lock:
        existing=getattr(engine,'cloud_status_sync',None)
        if existing is not None:
            return existing
        worker=StatusSync(engine)
        engine.cloud_status_sync=worker
        engine.bridge_status_wakeup=worker.wake.set
        threading.Thread(target=worker.run,name='reelstudio-cloud-status',daemon=True).start()
        import desktop_export
        desktop_export.start(engine, worker.closed)
        return worker
