"""Which programs run from a folder. Only Windows needs to know this before an update."""

import os
import sys
from pathlib import Path

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _QUERY_LIMITED = 0x1000
    _SNAPSHOT_PROCESSES = 0x2
    _INVALID = ctypes.c_void_p(-1).value

    class _Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Entry)]
    _kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Entry)]
    _kernel.OpenProcess.restype = wintypes.HANDLE
    _kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]  # fmt: skip

    def _all() -> list[tuple[int, int]]:
        """The id of every process and of its parent."""
        snapshot = _kernel.CreateToolhelp32Snapshot(_SNAPSHOT_PROCESSES, 0)
        if snapshot == _INVALID:
            return []
        found = []
        entry = _Entry(dwSize=ctypes.sizeof(_Entry))
        try:
            more = _kernel.Process32FirstW(snapshot, ctypes.byref(entry))
            while more:
                found.append((entry.th32ProcessID, entry.th32ParentProcessID))
                more = _kernel.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            _kernel.CloseHandle(snapshot)
        return found

    def program_of(process_id: int) -> Path | None:
        """The file of a process. ``None`` if it has ended or belongs to somebody else."""
        handle = _kernel.OpenProcess(_QUERY_LIMITED, False, process_id)
        if not handle:
            return None
        try:
            length = wintypes.DWORD(32768)
            buffer = ctypes.create_unicode_buffer(length.value)
            if not _kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
                return None
            return Path(buffer.value)
        finally:
            _kernel.CloseHandle(handle)

else:

    def _all() -> list[tuple[int, int]]:
        return []

    def program_of(process_id: int) -> Path | None:
        return None


def running_from(directory: Path) -> list[int]:
    """The ids of all processes whose program is in this folder or below, except this one."""
    root, own = os.path.normcase(directory.resolve()), os.path.normcase(sys.executable)
    found = []
    for process_id, _ in _all():
        program = program_of(process_id) if process_id != os.getpid() else None
        path = os.path.normcase(program) if program is not None else ""
        # The helper consists of two processes with the same program. The first one only waits.
        if path.startswith(root + os.sep) and not (process_id == os.getppid() and path == own):
            found.append(process_id)
    return found


def children_of_this_process() -> set[int]:
    """For example the Tor process, which ends together with Hermit."""
    return {child for child, parent in _all() if parent == os.getpid()}
