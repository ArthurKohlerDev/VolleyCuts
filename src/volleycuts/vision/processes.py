"""Bounded process I/O using the existing Windows Job Object supervisor."""

import asyncio
import base64
import json
import struct
import sys

from volleycuts.capture.processes import ProcessTree, drain_stderr
from volleycuts.vision.models import VisionError


async def read_bounded(reader, maximum):
    output = bytearray()
    while data := await reader.read(65536):
        output.extend(data)
        if len(output) > maximum:
            raise VisionError("process_output_limit")
    return bytes(output)


async def read_exact(reader, length):
    output = bytearray()
    while len(output) < length:
        data = await reader.read(length - len(output))
        if not data:
            raise VisionError("worker_communication_failed")
        output.extend(data)
    return bytes(output)


async def command(tree, args, *, maximum, timeout=15):
    proc = await tree.spawn(*args, stdin=asyncio.subprocess.DEVNULL)
    stderr = asyncio.create_task(drain_stderr(proc.stderr))
    try:
        async with asyncio.timeout(timeout):
            output = await read_bounded(proc.stdout, maximum)
            await proc.wait()
            if proc.returncode != 0:
                raise VisionError("media_process_failed")
            return output
    except BaseException:
        await tree.stop([proc])
        raise
    finally:
        if not stderr.done():
            stderr.cancel()
        await asyncio.gather(stderr, return_exceptions=True)
        tree.discard(proc)


class OCRProcess:
    START_TIMEOUT_SECONDS = 10
    REQUEST_TIMEOUT_SECONDS = 5

    def __init__(self):
        self.tree = None
        self.process = None
        self.stderr = None
        self.lock = asyncio.Lock()
        self.engine = None

    async def _response(self):
        size = struct.unpack("!I", await read_exact(self.process.stdout, 4))[0]
        if not 1 <= size <= 3 * 1024 * 1024:
            raise VisionError("worker_output_limit")
        value = json.loads(await read_exact(self.process.stdout, size))
        if value.get("ok") is not True:
            raise VisionError("ocr_unavailable")
        return value

    async def _start(self):
        self.tree = ProcessTree()
        self.process = await self.tree.spawn(
            sys.executable, "-m", "volleycuts.vision.worker", stdin=asyncio.subprocess.PIPE
        )
        self.stderr = asyncio.create_task(drain_stderr(self.process.stderr))
        async with asyncio.timeout(self.START_TIMEOUT_SECONDS):
            self.engine = (await self._response()).get("engine")

    async def analyze(self, frame, profile, *, preview=False):
        async with self.lock:
            try:
                if self.process is None:
                    await self._start()
                raw = json.dumps(
                    {
                        "rgb": base64.b64encode(frame.rgb).decode("ascii"),
                        "width": frame.width,
                        "height": frame.height,
                        "profile": profile.model_dump(),
                        "preview": preview,
                    },
                    allow_nan=False,
                    separators=(",", ":"),
                ).encode()
                if len(raw) > 3 * 1024 * 1024:
                    raise VisionError("worker_input_limit")
                async with asyncio.timeout(self.REQUEST_TIMEOUT_SECONDS):
                    self.process.stdin.write(struct.pack("!I", len(raw)) + raw)
                    await self.process.stdin.drain()
                    value = await self._response()
                return value["observations"]
            except asyncio.CancelledError:
                await self.close()
                raise
            except Exception:
                await self.close()
                raise VisionError("ocr_processing_failed") from None

    async def ready(self):
        async with self.lock:
            try:
                if self.process is None:
                    await self._start()
            except asyncio.CancelledError:
                await self.close()
                raise
            except Exception:
                await self.close()
                raise VisionError("ocr_unavailable") from None

    async def close(self):
        tree, self.tree = self.tree, None
        process, self.process = self.process, None
        stderr, self.stderr = self.stderr, None
        if tree:
            await tree.close()
            if process:
                tree.discard(process)
        if stderr:
            stderr.cancel()
            await asyncio.gather(stderr, return_exceptions=True)
