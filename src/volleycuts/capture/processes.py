"""Bounded, shell-free child processes and OS-level process-tree cleanup."""

import asyncio
import os
import signal
import subprocess
import ctypes
from ctypes import wintypes


class ProcessError(Exception):
    """Sanitized subprocess failure; commands and output are never included."""


class _WindowsReader:
    def __init__(self, stream):
        self.stream = stream

    async def read(self, size=-1):
        return await asyncio.to_thread(self.stream.read, size)

    async def readline(self):
        return await asyncio.to_thread(self.stream.readline)


class _WindowsWriter:
    def __init__(self, stream):
        self.stream = stream
        self.pending = bytearray()

    def write(self, data):
        self.pending.extend(data)

    async def drain(self):
        if self.pending:
            data = bytes(self.pending)
            self.pending.clear()
            await asyncio.to_thread(self._write, data)

    def _write(self, data):
        self.stream.write(data)
        self.stream.flush()

    def close(self):
        if self.stream:
            self.stream.close()


class _WindowsProcess:
    """Async facade over a Job-assigned suspended Popen process and pipe workers."""

    def __init__(self, process):
        self._process = process
        self.stdin = _WindowsWriter(process.stdin) if process.stdin else None
        self.stdout = _WindowsReader(process.stdout) if process.stdout else None
        self.stderr = _WindowsReader(process.stderr) if process.stderr else None

    @property
    def pid(self):
        return self._process.pid

    @property
    def returncode(self):
        self._process.poll()
        return self._process.returncode

    def terminate(self):
        self._process.terminate()

    def kill(self):
        self._process.kill()

    async def wait(self):
        return await asyncio.to_thread(self._process.wait)

    def close_pipes(self):
        for stream in (self._process.stdin, self._process.stdout, self._process.stderr):
            if stream:
                stream.close()


class ProcessTree:
    def __init__(self):
        self.processes: list[asyncio.subprocess.Process] = []
        self.job = None
        self.api = None
        self.closed = False
        if os.name == "nt":
            self._create_job()

    def _create_job(self):
        class Basic(ctypes.Structure):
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

        class Io(ctypes.Structure):
            _fields_ = [
                (name, ctypes.c_ulonglong)
                for name in (
                    "ReadOperationCount",
                    "WriteOperationCount",
                    "OtherOperationCount",
                    "ReadTransferCount",
                    "WriteTransferCount",
                    "OtherTransferCount",
                )
            ]

        class Extended(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", Basic),
                ("IoInfo", Io),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        self.api.CreateJobObjectW.restype = wintypes.HANDLE
        self.api.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
        ]
        self.api.SetInformationJobObject.restype = wintypes.BOOL
        self.api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.api.AssignProcessToJobObject.restype = wintypes.BOOL
        self.api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.api.OpenProcess.restype = wintypes.HANDLE
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.api.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self.api.TerminateJobObject.restype = wintypes.BOOL
        self.ntdll = ctypes.WinDLL("ntdll")
        self.ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
        self.ntdll.NtResumeProcess.restype = ctypes.c_long
        job = self.api.CreateJobObjectW(None, None)
        if not job:
            raise ProcessError("process supervision unavailable")
        limits = Extended()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.api.SetInformationJobObject(
            job, 9, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            self.api.CloseHandle(job)
            raise ProcessError("process supervision unavailable")
        self.job = job

    async def spawn(
        self, *argv: str, stdin=None, stdout=asyncio.subprocess.PIPE
    ) -> asyncio.subprocess.Process:
        if self.closed or not argv or any(not isinstance(arg, str) for arg in argv):
            raise ProcessError("invalid process request")
        try:
            if os.name == "nt":
                flags = (
                    getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | 0x00000004
                )
                raw = subprocess.Popen(
                    argv,
                    stdin=stdin,
                    stdout=stdout,
                    stderr=subprocess.PIPE,
                    creationflags=flags,
                    shell=False,
                )
                try:
                    if not self.api.AssignProcessToJobObject(self.job, raw._handle):
                        raise ProcessError("process supervision unavailable")
                    if self.ntdll.NtResumeProcess(raw._handle) != 0:
                        raise ProcessError("process supervision unavailable")
                except BaseException:
                    try:
                        raw.kill()
                        raw.wait(timeout=3)
                    except (OSError, subprocess.SubprocessError):
                        pass
                    for stream in (raw.stdin, raw.stdout, raw.stderr):
                        if stream:
                            stream.close()
                    raise
                proc = _WindowsProcess(raw)
            else:
                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    stdin=stdin,
                    stdout=stdout,
                    stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                )
        except (OSError, ValueError):
            raise ProcessError("process start failed") from None
        self.processes.append(proc)
        return proc

    def discard(self, proc: asyncio.subprocess.Process) -> None:
        """Forget a completed helper so long captures keep a bounded process index."""
        if proc in self.processes:
            self.processes.remove(proc)
        if hasattr(proc, "close_pipes"):
            proc.close_pipes()

    async def _kill_one(self, proc):
        if proc.returncode is not None:
            return
        try:
            if os.name == "nt":
                proc.kill()
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=3)
        except TimeoutError:
            pass

    async def stop(self, processes, grace: float = 3):
        """Stop selected pipeline children while keeping the Job Object open for validators."""
        selected = tuple(processes)
        for proc in selected:
            if proc.returncode is None:
                try:
                    if os.name == "nt":
                        proc.terminate()
                    else:
                        os.killpg(proc.pid, signal.SIGTERM)
                except (OSError, ProcessLookupError):
                    pass
        if selected:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*(proc.wait() for proc in selected), return_exceptions=True),
                    timeout=grace,
                )
            except TimeoutError:
                await asyncio.gather(*(self._kill_one(proc) for proc in selected))

    async def close(self, grace: float = 5):
        if self.closed:
            return
        self.closed = True
        for proc in self.processes:
            if proc.returncode is None:
                try:
                    if os.name == "nt":
                        proc.terminate()
                    else:
                        os.killpg(proc.pid, signal.SIGTERM)
                except (OSError, ProcessLookupError):
                    pass
        if self.processes:
            try:
                await asyncio.wait_for(
                    asyncio.gather(
                        *(proc.wait() for proc in self.processes), return_exceptions=True
                    ),
                    timeout=grace,
                )
            except TimeoutError:
                if os.name == "nt" and self.job:
                    if not self.api.TerminateJobObject(self.job, 1):
                        await asyncio.gather(*(self._kill_one(proc) for proc in self.processes))
                    else:
                        await asyncio.gather(
                            *(
                                asyncio.wait_for(proc.wait(), timeout=3)
                                for proc in self.processes
                                if proc.returncode is None
                            ),
                            return_exceptions=True,
                        )
                else:
                    await asyncio.gather(*(self._kill_one(proc) for proc in self.processes))
        if self.job:
            # KILL_ON_JOB_CLOSE is the crash/abrupt-parent safety net.
            self.api.CloseHandle(self.job)
            self.job = None
        for proc in self.processes:
            if hasattr(proc, "close_pipes"):
                proc.close_pipes()

    @property
    def alive(self) -> bool:
        return any(proc.returncode is None for proc in self.processes)


async def drain_stderr(reader):
    """Consume child diagnostics without retaining or logging possibly sensitive lines."""
    if reader is None:
        return
    while await reader.read(65536):
        pass


async def pump(source, destination, activity):
    """Forward media with backpressure and report only observed byte activity."""
    try:
        while chunk := await source.read(65536):
            destination.write(chunk)
            await destination.drain()
            activity()
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        destination.close()
