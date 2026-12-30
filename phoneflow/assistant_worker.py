"""Windowless independent AI worker, separate from the phone executor."""
import argparse
import subprocess
import sqlite3
import time
from pathlib import Path
from threading import Thread
from concurrent.futures import ThreadPoolExecutor
from .assistant.scheduler import Scheduler
from .device.queue import Foreground
from .resident_keepalive import background_python

ROOT=Path(__file__).resolve().parents[1]
# Eight two-phone boards. Only enabled plans occupy workers. Idle radios
# keep their own links without reserving an inference thread.
MAX_PARALLEL_PLANS=16

def ownership(work):
    return Foreground("assistant-plans/"+str(Path(work).resolve()))

def launch(work,*,broker_url=None):
    lock=ownership(work)
    if not lock.try_acquire():return
    lock.release()
    executable,flags=background_python()
    args=[executable,"-B","-m","phoneflow.assistant_worker","--work-dir",str(Path(work).resolve())]
    if broker_url:args.extend(("--unlock-broker",broker_url))
    process=subprocess.Popen(args,cwd=ROOT,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,**flags)
    Thread(target=process.wait,daemon=True).start()

def supervise(work,stop,broker_url=None,*,interval=10,session_unlocks=None):
    """Recover a crashed worker while the local console remains alive.
    Nothing is spawned for disabled or completed plans.
    """
    while not stop.wait(interval):
        try:
            sch=Scheduler(work)
            if session_unlocks is not None:session_unlocks.prune(sch)
            if any(p["enabled"] for p in sch.list()):
                if stop.is_set():break
                launch(work,broker_url=broker_url)
        except (OSError,ValueError,RuntimeError,sqlite3.Error):
            # Transient failures are retried at the next bounded check.
            continue


def run(work,unlock_broker=None):
    sch=Scheduler(work,unlock_broker=unlock_broker)
    lock=ownership(work)
    until=time.monotonic()+6
    while not lock.try_acquire():
        if time.monotonic()>=until:return
        time.sleep(.2)
    from .device.human_priority import PlanObservers
    observers=PlanObservers()
    last_observers=0
    try:
        # The ownership lock proves no other worker can still use these leases.
        if sch.recover_abandoned_worker():
            from .assistant.harness import abandon_worker_requests
            abandon_worker_requests(work)
        idle=time.monotonic()
        # Scheduler.claim atomically leases one occurrence per resource.
        # One blocked phone must not monopolize the entire worker.
        running=set()
        with ThreadPoolExecutor(max_workers=MAX_PARALLEL_PLANS) as pool:
            while True:
                for future in [f for f in running if f.done()]:
                    running.remove(future)
                    try:future.result()
                    except sqlite3.Error:pass
                plans=sch.list()
                if time.monotonic()-last_observers>=3:
                    observers.sync(sch,plans);last_observers=time.monotonic()
                enabled=sum(bool(p["enabled"]) for p in plans)
                if enabled or running:idle=time.monotonic()
                elif time.monotonic()-idle>12:return
                for _ in range(max(0,min(MAX_PARALLEL_PLANS,enabled)-len(running))):
                    running.add(pool.submit(sch.tick))
                time.sleep(.75)

    finally:
        observers.close()
        lock.release()

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--work-dir",type=Path,default=Path.cwd())
    p.add_argument("--unlock-broker")
    args=p.parse_args()
    from .assistant.unlock_broker import client
    run(args.work_dir,client(args.unlock_broker))

if __name__=="__main__":main()
