"""Diagnostics ONLY in actual model acceptance tests, which use synthetic data."""
import functools
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from server import local_intent


def synthetic_model_diagnostics(test):
    @functools.wraps(test)
    def run(*args, **kwargs):
        if sys.platform != "win32":
            return test(*args, **kwargs)
        original = local_intent.complete
        popen = subprocess.Popen
        calls = []

        def completion(prompt, schema, mode="fields"):
            with tempfile.TemporaryFile() as errors:
                processes = []
                def observed(command, *a, **kw):
                    if isinstance(command, list) and command[1:3] == ["-m", "scripts.local_model_worker"]:
                        kw["stderr"] = errors
                        proc = popen(command, *a, **kw)
                        processes.append(proc)
                        return proc
                    return popen(command, *a, **kw)
                started = time.monotonic()
                with patch.object(local_intent.subprocess, "Popen", observed):
                    raw = original(prompt, schema, mode)
                elapsed = time.monotonic() - started
                errors.seek(0, 2)
                errors.seek(max(0, errors.tell() - 12000))
                tail = errors.read(12000).decode("utf-8", errors="replace")
                calls.append((mode, elapsed, [p.returncode for p in processes], raw[:2000], tail))
                return raw

        try:
            with patch.object(local_intent, "complete", completion):
                return test(*args, **kwargs)
        except Exception:
            print(f"Synthetic Qwen diagnostic: {len(calls)} calls", flush=True)
            for mode, elapsed, codes, raw, tail in calls:
                print(f"mode={mode}, wall={elapsed:.1f}s, returncodes={codes}; synthetic stdout={raw!r}\nsynthetic stderr tail:\n{tail}", flush=True)
            raise

    return run
