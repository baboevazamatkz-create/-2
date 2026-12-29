"""Pinned completion transport must return plain UTF-8, not ANSI SGR."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import local_model_worker as worker
from server import windows_limits


class WindowsWorkerTransport(unittest.TestCase):
    def assert_plain_transport(self, mode="drafting"):
        with tempfile.TemporaryDirectory() as directory:
            files=[Path(directory)/n for n in ("llama-completion.exe","model.gguf","prompt.txt","schema.json")]
            for file in files:
                file.write_bytes(b"synthetic")
            argv=["local_model_worker.py",*(str(f) for f in files),mode]
            with patch.object(sys,"argv",argv), \
                    patch.object(windows_limits,"limit_worker") as limit, \
                    patch.object(worker.os,"chdir"), patch.object(worker.os,"umask"), \
                    patch.object(worker.subprocess,"run",return_value=subprocess.CompletedProcess([],0)) as run:
                with self.assertRaises(SystemExit) as result:
                    worker.main()
            self.assertEqual(result.exception.code,0)
            limit.assert_called_once_with(7*1024**3,240,3)
            args=run.call_args.args[0]
            self.assertEqual(run.call_args.kwargs,{"timeout":90 if mode=="drafting_compact" else 145})
            i=args.index("--simple-io")
            self.assertEqual(args[i+1:i+3],["--color","off"])
            self.assertEqual(args.count("--color"),1)
            for flag in ("--offline","--no-escape","--no-display-prompt","--single-turn"):
                self.assertIn(flag,args)
            self.assertEqual((Path(directory)/"system.txt").read_bytes(),(worker.DRAFTING_COMPACT_SYSTEM if mode=="drafting_compact" else worker.DRAFTING_SYSTEM).encode("utf-8"))
            self.assertEqual(args[args.index("-n")+1],"96" if mode=="drafting_compact" else "256")

    @unittest.skipUnless(sys.platform=="win32","Pinned Windows completion CLI")
    def test_native_windows_argv_is_uncolored_and_remains_bounded(self):
        self.assert_plain_transport()
        self.assert_plain_transport("drafting_compact")

    @unittest.skipUnless(sys.platform=="linux","Linux completion worker")
    def test_linux_transport_keeps_real_offline_boundary_call(self):
        import resource
        with tempfile.TemporaryDirectory() as directory:
            files=[Path(directory)/n for n in ("llama-completion","model.gguf","prompt.txt","schema.json")]
            for file in files:
                file.write_bytes(b"synthetic")
            argv=["local_model_worker.py",*(str(f) for f in files),"drafting"]
            with patch.object(sys,"argv",argv), patch.object(resource,"setrlimit") as limits, \
                    patch.object(worker,"offline") as offline, patch.object(worker.os,"execve") as execute, \
                    patch.object(worker.os,"chdir"), patch.object(worker.os,"umask"):
                worker.main()
            offline.assert_called_once_with()
            self.assertEqual(limits.call_count,5)
            args=execute.call_args.args[1]
            self.assertNotIn("--color",args)
            self.assertIn("--offline",args)
            self.assertIn("--no-escape",args)
            self.assertEqual(args[args.index("-sys")+1],worker.DRAFTING_SYSTEM)

    @unittest.skipIf(sys.platform=="win32","Covered by native Windows argv test")
    def test_simulated_windows_branch_is_uncolored_and_remains_bounded(self):
        # No Windows job or binary is claimed here; this is a platform-branch
        # unit test with transport and resource call assertions.
        with patch.object(sys,"platform","win32"):
            self.assert_plain_transport()


if __name__=="__main__":
    unittest.main()
