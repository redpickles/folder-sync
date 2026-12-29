"""Single-instance enforcement for folder-sync (Windows).

Implements docs/one-app-instance-enforce.md v2.1.0:
- Layer A: job object with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE.
- Layer B1: named mutex; waiters wait for readiness, then ask the holder
  to focus itself over a named pipe and exit.
- Layer B1a: manual-reset readiness event (signal persists; probes safe);
  takeover path recreates it.
- Layer B2: stray sweep via tagged windows (SetProp/EnumWindows).
All hardening degrades silently on failure.
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

APP_GUID = "FolderSync.App"
MUTEX_NAME = f"Local\\{APP_GUID}"
EVENT_NAME = f"Local\\{APP_GUID}.Ready"
PIPE_NAME = rf"\\.\pipe\{APP_GUID}.Focus"
GRACE_SECONDS = 30

kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32

# --- prototypes (64-bit safe) ---
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenEventW.restype = wintypes.HANDLE
kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.SetEvent.restype = wintypes.BOOL
kernel32.SetEvent.argtypes = [wintypes.HANDLE]
kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
kernel32.CreateNamedPipeW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
]
kernel32.ConnectNamedPipe.restype = wintypes.BOOL
kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
kernel32.ReadFile.restype = wintypes.BOOL
kernel32.ReadFile.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
kernel32.WriteFile.restype = wintypes.BOOL
kernel32.WriteFile.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.TerminateProcess.restype = wintypes.BOOL
kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
kernel32.CreateJobObjectW.restype = wintypes.HANDLE
kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
kernel32.SetInformationJobObject.restype = wintypes.BOOL
kernel32.SetInformationJobObject.argtypes = [
    wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong,
]
kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
user32.GetPropW.restype = ctypes.c_void_p
user32.GetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
user32.SetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, ctypes.c_void_p]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]

WAIT_OBJECT_0 = 0
SYNCHRONIZE = 0x00100000
PROCESS_TERMINATE = 0x0001
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
PIPE_ACCESS_INBOUND = 0x1
PIPE_TYPE_MESSAGE = 0x4
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9

_job_handle = None  # module-level: the job dies with this process


# ---------------------------------------------------------------- Layer A

def assign_job() -> None:
    """Put this process in a kill-on-close job. Best effort; nested jobs
    may be refused in sandboxes — degrade silently."""
    global _job_handle
    try:
        class BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IoCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class ExtLimit(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimit),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return
        info = ExtLimit()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if kernel32.SetInformationJobObject(
            job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info), ctypes.sizeof(info),
        ):
            kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess())
            _job_handle = job
    except Exception:
        pass


# ------------------------------------------------------- Layer B1 lock

def acquire_lock(retries: int = 0, retry_delay: float = 1.0):
    """Try to become the instance. Returns a mutex handle, or None."""
    for attempt in range(retries + 1):
        h = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if not h:  # NULL/0 is invalid
            return None
        if kernel32.WaitForSingleObject(h, 0) == WAIT_OBJECT_0:
            return h
        kernel32.CloseHandle(h)
        if attempt < retries:
            time.sleep(retry_delay)
    return None


def create_ready_event():
    """Manual-reset, initially unsignaled. The signal persists for all
    later waiters and probes (invariant 5)."""
    return kernel32.CreateEventW(None, True, False, EVENT_NAME)


def signal_ready(event) -> None:
    if event:
        kernel32.SetEvent(event)


def wait_ready(grace: float = GRACE_SECONDS) -> bool:
    """Wait for the holder to signal readiness. True = healthy instance."""
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        ev = kernel32.OpenEventW(SYNCHRONIZE, False, EVENT_NAME)
        if ev:
            if kernel32.WaitForSingleObject(ev, 2000) == WAIT_OBJECT_0:
                kernel32.CloseHandle(ev)
                return True
            kernel32.CloseHandle(ev)
        time.sleep(0.5)
    return False


# ------------------------------------------------------- focus pipe

def send_focus() -> bool:
    """Ask the running instance to raise its window. Best effort."""
    try:
        pipe = kernel32.CreateFileW(
            PIPE_NAME, GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None,
        )
        if not pipe:
            return False
        written = wintypes.DWORD()
        kernel32.WriteFile(pipe, b"focus", 5, ctypes.byref(written), None)
        kernel32.CloseHandle(pipe)
        return True
    except Exception:
        return False


def listen_for_focus(on_focus) -> None:
    """Background loop: accept one focus request and invoke on_focus
    (called from this thread — schedule GUI work via root.after)."""
    def loop():
        while True:
            try:
                pipe = kernel32.CreateNamedPipeW(
                    PIPE_NAME, PIPE_ACCESS_INBOUND, PIPE_TYPE_MESSAGE,
                    1, 512, 512, 0, None,
                )
                if not pipe:
                    return
                if kernel32.ConnectNamedPipe(pipe, None):
                    buf = ctypes.create_string_buffer(16)
                    read = wintypes.DWORD()
                    if kernel32.ReadFile(pipe, buf, 16, ctypes.byref(read), None):
                        on_focus()
                kernel32.CloseHandle(pipe)
            except Exception:
                return
    threading.Thread(target=loop, daemon=True).start()


# ------------------------------------------------------- Layer B2 sweep

def tag_window(hwnd) -> None:
    if hwnd:
        user32.SetPropW(hwnd, APP_GUID, ctypes.c_void_p(1))


def sweep_strays() -> None:
    """Kill processes owning windows tagged with our GUID. Best effort;
    elevated strays may resist (known limitation) — degrade silently."""
    try:
        pids = []
        proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def cb(hwnd, _):
            if user32.GetPropW(hwnd, APP_GUID):
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value:
                    pids.append(pid.value)
            return True

        user32.EnumWindows(proc, 0)
        for pid in set(pids):
            try:
                h = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
                if h:
                    kernel32.TerminateProcess(h, 0)
                    kernel32.CloseHandle(h)
            except Exception:
                pass
    except Exception:
        pass
