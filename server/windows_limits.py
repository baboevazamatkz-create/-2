"""Native Windows subprocess resource bounds; not a network or filesystem sandbox."""
import ctypes as c
import sys
from ctypes import wintypes as w

_jobs = []  # Keep the non-inheritable handles alive until worker exit.


class BasicLimits(c.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", c.c_longlong),
        ("PerJobUserTimeLimit", c.c_longlong),
        ("LimitFlags", w.DWORD),
        ("MinimumWorkingSetSize", c.c_size_t),
        ("MaximumWorkingSetSize", c.c_size_t),
        ("ActiveProcessLimit", w.DWORD),
        ("Affinity", c.c_size_t),
        ("PriorityClass", w.DWORD),
        ("SchedulingClass", w.DWORD),
    ]


class IO(c.Structure):
    _fields_ = [(name, c.c_ulonglong) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
    )]


class ExtendedLimits(c.Structure):
    _fields_ = [
        ("BasicLimitInformation", BasicLimits),
        ("IoInfo", IO),
        ("ProcessMemoryLimit", c.c_size_t),
        ("JobMemoryLimit", c.c_size_t),
        ("PeakProcessMemoryUsed", c.c_size_t),
        ("PeakJobMemoryUsed", c.c_size_t),
    ]


def limit_worker(memory_bytes, seconds, processes):
    """Fail closed before parsing or model execution if a Job cannot be set."""
    if sys.platform != "win32":
        raise RuntimeError("Windows Job Objects require Windows")
    k = c.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = [c.c_void_p, w.LPCWSTR]
    k.CreateJobObjectW.restype = w.HANDLE
    k.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
    k.SetInformationJobObject.restype = w.BOOL
    k.GetCurrentProcess.argtypes = []
    k.GetCurrentProcess.restype = w.HANDLE
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k.AssignProcessToJobObject.restype = w.BOOL
    k.CloseHandle.argtypes = [w.HANDLE]
    k.CloseHandle.restype = w.BOOL
    job = k.CreateJobObjectW(None, None)
    if not job:
        raise c.WinError(c.get_last_error())
    limits = ExtendedLimits()
    # JOB_TIME | ACTIVE_PROCESS | JOB_MEMORY | KILL_ON_JOB_CLOSE.
    limits.BasicLimitInformation.LimitFlags = 0x4 | 0x8 | 0x200 | 0x2000
    limits.BasicLimitInformation.PerJobUserTimeLimit = seconds * 10_000_000
    limits.BasicLimitInformation.ActiveProcessLimit = processes
    limits.JobMemoryLimit = memory_bytes
    if not k.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits)):
        error = c.WinError(c.get_last_error())
        k.CloseHandle(job)
        raise error
    if not k.AssignProcessToJobObject(job, k.GetCurrentProcess()):
        error = c.WinError(c.get_last_error())
        k.CloseHandle(job)
        raise error
    _jobs.append(job)
