"""
core/win_process_group.py
Agrupa procesos de la app en Windows para el Administrador de tareas:

  ambilight-control.exe
  └── core-ambilight.exe  (o core-colorfull.exe)

- AppUserModelID común → Windows trata la familia como una sola app
- Job Object → el hijo queda en el mismo job que el padre (grupo de procesos)
"""
from __future__ import annotations

import sys
from typing import Optional

APP_USER_MODEL_ID = "Ambilight.Control"
_JOB_HANDLE: Optional[int] = None


def set_app_user_model_id(app_id: str = APP_USER_MODEL_ID) -> None:
    """Debe llamarse pronto en cada proceso (UI y core)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def ensure_job() -> Optional[int]:
    """
    Crea (una vez) un Job Object en el proceso UI.
    Los procesos asignados al job se gestionan como grupo.
    """
    global _JOB_HANDLE
    if sys.platform != "win32":
        return None
    if _JOB_HANDLE:
        return _JOB_HANDLE
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]

        handle = kernel32.CreateJobObjectW(None, "AmbilightControl_Job_v1")
        if not handle:
            return None

        # KILL_ON_JOB_CLOSE: al cerrar la UI, Windows termina los cores del job
        JobObjectExtendedLimitInformation = 9
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
                ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        kernel32.SetInformationJobObject(
            handle,
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )

        # Intentar meter la UI en el job (puede fallar si ya está en otro job)
        try:
            kernel32.AssignProcessToJobObject(handle, kernel32.GetCurrentProcess())
        except Exception:
            pass

        _JOB_HANDLE = int(handle)
        return _JOB_HANDLE
    except Exception:
        return None


def assign_pid_to_job(pid: int) -> bool:
    """Asigna un proceso hijo (por PID) al Job Object del grupo Ambilight."""
    if sys.platform != "win32" or not pid:
        return False
    handle = ensure_job()
    if not handle:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        PROCESS_SET_QUOTA = 0x0100
        PROCESS_TERMINATE = 0x0001
        PROCESS_QUERY_INFORMATION = 0x0400
        access = PROCESS_SET_QUOTA | PROCESS_TERMINATE | PROCESS_QUERY_INFORMATION

        kernel32.OpenProcess.restype = wintypes.HANDLE
        hproc = kernel32.OpenProcess(access, False, int(pid))
        if not hproc:
            return False
        try:
            ok = bool(kernel32.AssignProcessToJobObject(wintypes.HANDLE(handle), hproc))
            return ok
        finally:
            kernel32.CloseHandle(hproc)
    except Exception:
        return False
