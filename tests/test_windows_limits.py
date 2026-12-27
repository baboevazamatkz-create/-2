"""Native Windows resource bounds are tested in the actual Windows CI runner."""
import os
import subprocess
import sys
import unittest


@unittest.skipUnless(sys.platform == "win32", "Windows Job Objects")
class WindowsLimits(unittest.TestCase):
    def launch(self, code):
        return subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            env={**os.environ, "PYTHONUTF8": "1"},
            encoding="utf-8",
            timeout=20,
        )

    def test_job_memory_rejects_large_allocation(self):
        result = self.launch(
            "from server.windows_limits import limit_worker; "
            "limit_worker(128*1024**2, 8, 2); "
            "print('ready', flush=True); "
            "x=bytearray(512*1024**2)"
        )
        self.assertIn("ready", result.stdout, result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MemoryError", result.stderr)

    def test_child_process_inherits_job(self):
        result = self.launch(
            "from server.windows_limits import limit_worker; "
            "import subprocess,sys; limit_worker(128*1024**2, 8, 1); "
            "print('ready', flush=True); "
            "subprocess.run([sys.executable, '-c', 'print(123)'], check=True)"
        )
        self.assertIn("ready", result.stdout, result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("123\n", result.stdout)
