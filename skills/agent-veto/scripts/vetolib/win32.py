"""The few calls of the Windows API that veto needs, through ctypes. Imported on Windows only."""

import ctypes
import msvcrt
import time
from ctypes import wintypes

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_ntdll = ctypes.WinDLL("ntdll")

# --- byte-range locks

_LOCKFILE_FAIL_IMMEDIATELY, _LOCKFILE_EXCLUSIVE_LOCK = 0x1, 0x2
_HELD = (33, 997)  # ERROR_LOCK_VIOLATION, ERROR_IO_PENDING: somebody else holds the byte


class _Overlapped(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t), ("Offset", wintypes.DWORD),
                ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]


_kernel32.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                 ctypes.POINTER(_Overlapped)]
_kernel32.UnlockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                   ctypes.POINTER(_Overlapped)]


def try_lock(file, shared):
    """Lock the first byte of the open `file`, shared or exclusive. False at once if that is not possible."""
    flags = _LOCKFILE_FAIL_IMMEDIATELY | (0 if shared else _LOCKFILE_EXCLUSIVE_LOCK)
    if _kernel32.LockFileEx(msvcrt.get_osfhandle(file.fileno()), flags, 0, 1, 0, ctypes.byref(_Overlapped())):
        return True
    error = ctypes.get_last_error()
    if error in _HELD:
        return False
    raise ctypes.WinError(error)


def unlock(file):
    """Release the lock that try_lock() took on `file`."""
    if not _kernel32.UnlockFileEx(msvcrt.get_osfhandle(file.fileno()), 0, 1, 0, ctypes.byref(_Overlapped())):
        raise ctypes.WinError(ctypes.get_last_error())


# --- job objects: a process and everything that it starts, to be stopped together

_EXTENDED_LIMITS, _ACCOUNTING = 9, 1  # classes of information about a job
_KILL_ON_JOB_CLOSE, _BREAKAWAY_OK = 0x2000, 0x0800
_STOPPING = 10  # seconds to wait at most for the processes of a stopped job to be gone


class _BasicLimits(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BasicLimits), ("IoInfo", ctypes.c_ulonglong * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


class _Accounting(ctypes.Structure):
    _fields_ = [("TotalUserTime", ctypes.c_longlong), ("TotalKernelTime", ctypes.c_longlong),
                ("ThisPeriodTotalUserTime", ctypes.c_longlong), ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
                ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]


_kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
_kernel32.CreateJobObjectW.restype = wintypes.HANDLE
_kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
_kernel32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                ctypes.c_void_p]
_kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
_kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
_ntdll.NtResumeProcess.restype = ctypes.c_long


def _limit(job, flags):
    limits = _ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = flags
    return _kernel32.SetInformationJobObject(job, _EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits))


def new_job(process, breakaway=True):
    """A job that holds the process with the handle `process`, so that everything it starts is in it too, or None
    if there is none to be had. When the last handle of the job closes, also when veto is killed, all of it
    is stopped. Without `breakaway`, a process in it cannot start one outside it."""
    job = _kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    flags = _KILL_ON_JOB_CLOSE | (_BREAKAWAY_OK if breakaway else 0)
    if _limit(job, flags) and _kernel32.AssignProcessToJobObject(job, process):
        return job
    _kernel32.CloseHandle(job)
    return None


def resume(process):
    """Let a process run that was started suspended."""
    if _ntdll.NtResumeProcess(process) < 0:
        raise OSError("Windows did not let a process that veto started run")


def _active(job):
    info = _Accounting()
    if not _kernel32.QueryInformationJobObject(job, _ACCOUNTING, ctypes.byref(info), ctypes.sizeof(info), None):
        return 0
    return info.ActiveProcesses


def end_job(job):
    """Stop every process in `job`, wait until they are gone, and close it."""
    _kernel32.TerminateJobObject(job, 1)
    deadline = time.monotonic() + _STOPPING  # their files and folders are free only once they are gone
    while _active(job) and time.monotonic() < deadline:
        time.sleep(0.01)
    _kernel32.CloseHandle(job)


def release_job(job):
    """Close `job` and let what is still running in it go on."""
    _limit(job, _BREAKAWAY_OK)
    _kernel32.CloseHandle(job)


# --- output that nobody reads any more

_ERROR_NO_DATA = 232  # the pipe is being closed
_kernel32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                ctypes.c_void_p]


def reader_gone(stream):
    """True if `stream` writes into a pipe whose reader has gone. Writes nothing."""
    try:
        handle = msvcrt.get_osfhandle(stream.fileno())
    except (AttributeError, OSError, ValueError):
        return False
    written = wintypes.DWORD()
    if _kernel32.WriteFile(handle, b"", 0, ctypes.byref(written), None):
        return False
    return ctypes.get_last_error() == _ERROR_NO_DATA
