"""윈도 프로세스 몇 가지 — 이름으로 찾기 · 살아 있나 · 관리자 권한인가 · 끄기 (ctypes 만, 패키지를 더하지 않는다).
게임 다시 켜기(restart)가 쓴다."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as w
import os

SYNCHRONIZE, PROCESS_TERMINATE, PROCESS_QUERY_LIMITED_INFORMATION = 0x00100000, 0x0001, 0x1000
TOKEN_QUERY, TOKEN_ELEVATION = 0x0008, 20
WAIT_TIMEOUT, ERROR_ACCESS_DENIED = 0x102, 5

_k32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None
_adv = ctypes.WinDLL("advapi32", use_last_error=True) if os.name == "nt" else None
_psapi = ctypes.WinDLL("psapi", use_last_error=True) if os.name == "nt" else None
if _k32 is not None:
    _k32.OpenProcess.restype = w.HANDLE
    _k32.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    _k32.CloseHandle.argtypes = (w.HANDLE,)
    _k32.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
    _k32.TerminateProcess.argtypes = (w.HANDLE, w.UINT)
    _k32.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD))
    _adv.OpenProcessToken.argtypes = (w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE))
    _adv.GetTokenInformation.argtypes = (w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD))


def is_admin() -> bool:
    """이 프로그램이 관리자 권한인가."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def _open(pid: int, access: int):
    return _k32.OpenProcess(access, False, pid)


def _all_pids() -> list[int]:
    n = 4096
    while True:
        arr = (w.DWORD * n)()
        got = w.DWORD()
        if not _psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got)):
            return []
        count = got.value // ctypes.sizeof(w.DWORD)
        if count < n:
            return list(arr[:count])
        n *= 2


def _image(pid: int) -> str | None:
    h = _open(pid, PROCESS_QUERY_LIMITED_INFORMATION)
    if not h:
        return None
    try:
        buf, size = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
        return buf.value if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else None
    finally:
        _k32.CloseHandle(h)


def pids(exe: str) -> list[int]:
    """실행 파일 이름(대소문자 무시, 'NexonPlug.exe')으로 떠 있는 프로세스들."""
    want = exe.lower()
    return [p for p in _all_pids() if p and (img := _image(p)) and os.path.basename(img).lower() == want]


def alive(pid: int) -> bool:
    """프로세스가 아직 있나 (창이 사라진 뒤에도 끝나는 데 시간이 걸린다)."""
    h = _open(pid, SYNCHRONIZE)
    if not h:
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED  # 권한이 없어 못 연 것은 아직 있는 것, 그 밖은 없는 것
    try:
        return _k32.WaitForSingleObject(h, 0) == WAIT_TIMEOUT
    finally:
        _k32.CloseHandle(h)


def elevated(pid: int) -> bool | None:
    """관리자 권한(상승된 토큰)으로 도는가. 열어 볼 수 없으면 None."""
    h = _open(pid, PROCESS_QUERY_LIMITED_INFORMATION)
    if not h:
        return None
    tok = w.HANDLE()
    try:
        if not _adv.OpenProcessToken(h, TOKEN_QUERY, ctypes.byref(tok)):
            return None
        try:
            v, n = w.DWORD(), w.DWORD()
            if not _adv.GetTokenInformation(tok, TOKEN_ELEVATION, ctypes.byref(v), ctypes.sizeof(v), ctypes.byref(n)):
                return None
            return bool(v.value)
        finally:
            _k32.CloseHandle(tok)
    finally:
        _k32.CloseHandle(h)


def kill(pid: int) -> bool:
    """프로세스를 끈다 (작업 관리자의 '작업 끝내기'). 열 수 없으면 False."""
    h = _open(pid, PROCESS_TERMINATE)
    if not h:
        return False
    try:
        return bool(_k32.TerminateProcess(h, 1))
    finally:
        _k32.CloseHandle(h)
