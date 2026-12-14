"""Run external programs (Tesseract, Ghostscript) so they never outlive doctools.

Cancelling a long command (Ctrl+C, the web UI's Cancel button, a killed process) must not leave
tesseract.exe or gswin64c.exe running in the background:

- On Windows, :func:`install` puts this process in a job object that kills every process in it
  when the last handle closes, i.e. when Python exits for *any* reason, including TerminateProcess.
  Child processes join the job automatically.
- Everywhere, children started with :func:`run` are tracked; on SIGTERM / SIGINT / SIGBREAK they
  (and on Ctrl+C) are terminated, no new ones start, and the command exits through normal clean-up (temporary
  folders are removed by their ``with`` blocks).
"""

import os
import signal
import subprocess
import sys
import threading

_children: set[subprocess.Popen] = set()
_lock = threading.Lock()
_cancelled = threading.Event()
_installed = False
_job = None  # Windows job handle; kept open for the life of the process


class Cancelled(KeyboardInterrupt):
    """Raised when the command is asked to stop."""


def cancelled() -> bool:
    return _cancelled.is_set()


def run(args: list[str], env: dict | None = None) -> subprocess.CompletedProcess:
    """Like ``subprocess.run(args, capture_output=True, text=True)``, but tracked so it can be cancelled."""
    with _lock:
        if _cancelled.is_set():
            raise Cancelled()
        process = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        _children.add(process)
    try:
        stdout, stderr = process.communicate()
    finally:
        with _lock:
            _children.discard(process)
    if _cancelled.is_set():
        raise Cancelled()
    return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)


def terminate_children() -> None:
    """Stop every tracked child process now and refuse to start new ones."""
    _cancelled.set()
    with _lock:
        children = list(_children)
    for process in children:
        try:
            process.kill()
        except OSError:
            pass


def _on_signal(signum, frame) -> None:
    terminate_children()
    raise Cancelled()


def _kill_on_close_job() -> None:
    """Windows: put this process (and so its future children) in a kill-on-close job object."""
    global _job
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return
    limits = ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    extended_limit_information = 9
    if kernel32.SetInformationJobObject(job, extended_limit_information, ctypes.byref(limits), ctypes.sizeof(limits)):
        if kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
            _job = job  # never closed: the handle closing at exit is what kills the children
            return
    kernel32.CloseHandle(job)


def install() -> None:
    """Call once at start-up of the command line program (not when doctools is used as a library)."""
    global _installed
    if _installed:
        return
    _installed = True
    if sys.platform == "win32" and os.environ.get("DOCTOOLS_NO_JOB") != "1":
        try:
            _kill_on_close_job()
        except (OSError, AttributeError):
            pass
    if threading.current_thread() is not threading.main_thread():
        return
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        number = getattr(signal, name, None)
        if number is not None:
            try:
                signal.signal(number, _on_signal)
            except (OSError, ValueError):
                pass
