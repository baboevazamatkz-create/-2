"""Read projections. Only authorized project snapshots reach this module.

Cache entries are hints. File access, scope resolution and review still use authoritative
state. The UTC/local date used by evidence validity is part of the read key.
"""

import json
from collections import OrderedDict
from datetime import date
from hashlib import sha256
from threading import Lock

from fastapi import HTTPException

from . import artifacts, orchestrator

lock = Lock()
cache = OrderedDict()


def fingerprint(p):
    # Review assigns a fresh revision on every decision. Placement may change
    # without a new review, so include explicit block and relationship keys.
    context = [
        p["id"],
        date.today().isoformat(),
        p.get("preferences", {}),
        {k:v.get("revision") for k,v in p.get("blockRegister",{}).items()},
        [(b["id"], b["name"], b["type"], b["kind"]) for b in p["blocks"]],
        p["links"],
        p.get("sharedIncomplete", False),
        p.get("sharedContext", []),
        [
            (
                d["id"],
                d["revision"],
                d["status"],
                d["kind"],
                d["scope"],
                d["blocks"],
                d.get("sourceContext"),
                d.get("replaces"),
            )
            for d in p["docs"]
        ],
    ]
    return sha256(
        json.dumps(context, ensure_ascii=False, sort_keys=True).encode()
    ).digest()


def views(con, p):
    scope = fingerprint(p)
    results = []
    for draft in p["drafts"]:
        state = sha256(
            json.dumps(draft, ensure_ascii=False, sort_keys=True).encode()
        ).digest()
        key = (p["id"], scope, state)
        with lock:
            entry = cache.get(key)
            if entry is not None:
                cache.move_to_end(key)
        if entry is None:
            entry = orchestrator.assemble(p, draft)
            if len(json.dumps(entry, ensure_ascii=False)) < 250000:
                with lock:
                    cache[key] = entry
                    while len(cache) > 96:
                        cache.popitem(last=False)
        if entry["artifact"]:
            # A cached result cannot turn a lost file into a successful delivery.
            try:
                artifacts.read(con, p, entry)
            except HTTPException as err:
                entry = dict(
                    entry,
                    artifact={},
                    stage="failed",
                    plan=[*entry["plan"][:-1], "Восстановить файл"],
                    failure=str(err.detail),
                )
        results.append(entry)
    return results
