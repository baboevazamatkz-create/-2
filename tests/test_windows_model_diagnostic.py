"""Real native model smoke; only fixed synthetic input can enter diagnostic logs.

This is deliberately a test wrapper, never an API/env-controlled debug mode.
Production completion still suppresses stderr entirely.
"""
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from server import local_intent


@unittest.skipUnless(sys.platform == "win32" and local_intent.available(),
                     "Native optional Qwen installation")
class WindowsModelDiagnostic(unittest.TestCase):
    def test_real_pinned_worker_synthetic_field(self):
        query = "Кто обеспечивал поставку для сборки узла?"
        real_popen = subprocess.Popen
        processes = []
        with tempfile.TemporaryFile() as errors:
            def diagnostic_popen(command, **kwargs):
                self.assertEqual(command[1:3], ["-m", "scripts.local_model_worker"])
                self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
                kwargs["stderr"] = errors
                proc = real_popen(command, **kwargs)
                processes.append(proc)
                return proc

            start = time.monotonic()
            with patch.object(local_intent.subprocess, "Popen", diagnostic_popen):
                raw = local_intent.complete(query, local_intent.SCHEMA)
            elapsed = time.monotonic() - start
            errors.seek(0, 2)
            size = errors.tell()
            errors.seek(max(0, size - 12000))
            tail = errors.read(12000).decode("utf-8", errors="replace")
            codes = [proc.returncode for proc in processes]
            result = local_intent.validate(query, raw)
            # All input here is a fixed, invented string and static schema.
            # Return codes/time and synthetic native diagnostic tail are safe.
            self.assertEqual(
                [key for key, _start, _end in result], ["Поставщик"],
                f"native worker returncodes={codes}, wall={elapsed:.1f}s, "
                f"synthetic stdout={raw[:500]!r}, stderr tail:\n{tail}",
            )
