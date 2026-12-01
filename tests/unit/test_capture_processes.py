import asyncio
import ctypes
import os
import sys

from volleycuts.capture.processes import ProcessTree, drain_stderr


def test_process_tree_reaps_a_running_child_on_stop():
    async def exercise():
        tree = ProcessTree()
        process = await tree.spawn(
            sys.executable,
            "-c",
            "import time; time.sleep(60)",
            stdout=asyncio.subprocess.DEVNULL,
        )
        stderr_task = asyncio.create_task(drain_stderr(process.stderr))
        await asyncio.sleep(0.05)
        assert process.returncode is None
        await tree.close(grace=0.1)
        assert process.returncode is not None
        assert not tree.alive
        await stderr_task

    asyncio.run(exercise())


def test_process_tree_observes_unexpected_child_exit():
    async def exercise():
        tree = ProcessTree()
        process = await tree.spawn(
            sys.executable,
            "-c",
            "raise SystemExit(23)",
            stdout=asyncio.subprocess.DEVNULL,
        )
        stderr_task = asyncio.create_task(drain_stderr(process.stderr))
        assert await process.wait() == 23
        await tree.close()
        assert not tree.alive
        await stderr_task

    asyncio.run(exercise())


def test_windows_job_object_terminates_descendants():
    if os.name != "nt":
        return

    async def exercise():
        tree = ProcessTree()
        process = await tree.spawn(
            sys.executable,
            "-c",
            "import subprocess,sys,time; "
            "child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']); "
            "print(child.pid,flush=True); time.sleep(60)",
        )
        stderr_task = asyncio.create_task(drain_stderr(process.stderr))
        child_pid = int(await asyncio.wait_for(process.stdout.readline(), timeout=5))
        await asyncio.sleep(0.1)  # Let the child inherit the assigned Job Object.
        await tree.close(grace=0.1)
        await process.stdout.read()
        await stderr_task

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.OpenProcess(0x1000, False, child_pid)
        if handle:
            code = ctypes.c_ulong()
            try:
                assert kernel.GetExitCodeProcess(handle, ctypes.byref(code))
                assert code.value != 259  # STILL_ACTIVE
            finally:
                kernel.CloseHandle(handle)

    asyncio.run(exercise())
