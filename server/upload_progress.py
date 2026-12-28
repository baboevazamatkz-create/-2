"""Ephemeral page counters for the active upload, never document content."""
from threading import Lock
from time import monotonic
import re

_lock = Lock()
_jobs = {}
TTL = 900
CAPACITY = 512

def valid(key):
    return bool(re.fullmatch(r"[a-zA-Z0-9-]{16,64}", key))

def publish(owner, project, job, done, total):
    if not valid(job):
        return
    now = monotonic()
    with _lock:
        for k, value in list(_jobs.items()):
            if now - value[0] > TTL:
                _jobs.pop(k, None)
        k = (owner, project, job)
        if k not in _jobs and len(_jobs) >= CAPACITY:
            _jobs.pop(min(_jobs, key=lambda k: _jobs[k][0]), None)
        _jobs[k] = (now, done, total)

def read(owner, project, job):
    with _lock:
        v = _jobs.get((owner, project, job))
        if v and monotonic() - v[0] <= TTL:
            return {"processed": v[1], "total": v[2]}
    return {"processed": 0, "total": None}
