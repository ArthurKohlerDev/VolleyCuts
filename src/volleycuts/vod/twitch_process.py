"""Bounded requests to the Streamlink process under the existing process supervisor."""

import asyncio
import json
import sys

from volleycuts.capture.processes import ProcessTree, drain_stderr
from volleycuts.vod.twitch_access import AccessError


class TwitchWorker:
    def __init__(self):
        self.tree = ProcessTree()
        self.process = None
        self.stderr = None
        self.lock = asyncio.Lock()

    async def request(self, operation, **fields):
        async with self.lock:
            return await self._request(operation, **fields)

    async def _request(self, operation, **fields):
        if self.process is None:
            self.process = await self.tree.spawn(
                sys.executable,
                "-B",
                "-m",
                "volleycuts.vod.twitch_worker",
                stdin=asyncio.subprocess.PIPE,
            )
            self.stderr = asyncio.create_task(drain_stderr(self.process.stderr))
        try:
            async with asyncio.timeout(45):
                raw = (
                    json.dumps({"operation": operation, **fields}, allow_nan=False).encode() + b"\n"
                )
                if len(raw) > 65536:
                    raise AccessError("vod_worker_request")
                self.process.stdin.write(raw)
                await self.process.stdin.drain()
                response = await self.process.stdout.readline()
                if not response or len(response) > 1024**2:
                    raise AccessError("vod_worker_failed")
                value = json.loads(response)
                if not value.get("ok"):
                    category = value.get("error")
                    if (
                        not isinstance(category, str)
                        or not category.startswith(("vod_", "invalid_vod_"))
                        or len(category) > 80
                    ):
                        category = "vod_access_failed"
                    raise AccessError(category)
                return value["data"]
        except asyncio.CancelledError:
            await self.close()
            raise
        except AccessError:
            raise
        except Exception:
            await self.close()
            raise AccessError("vod_worker_failed") from None

    async def close(self):
        await self.tree.close()
        self.process = None
        if self.stderr:
            self.stderr.cancel()
            await asyncio.gather(self.stderr, return_exceptions=True)
            self.stderr = None
