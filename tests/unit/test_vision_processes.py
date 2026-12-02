import asyncio
import sys

import pytest

from volleycuts.capture.processes import ProcessTree
from volleycuts.vision.models import Frame, VisionError, initial_profiles
from volleycuts.vision.processes import OCRProcess


@pytest.mark.parametrize("mode", ["timeout", "invalid_length"])
def test_broken_ocr_worker_is_killed_and_does_not_expose_output(mode):
    async def exercise():
        tree = ProcessTree()
        script = (
            "import time; time.sleep(60)"
            if mode == "timeout"
            else "import sys,time;sys.stdout.buffer.write(bytes([255])*4);sys.stdout.buffer.flush();time.sleep(60)"
        )
        process = await tree.spawn(sys.executable, "-c", script, stdin=asyncio.subprocess.PIPE)
        worker = OCRProcess()
        worker.tree, worker.process = tree, process
        worker.REQUEST_TIMEOUT_SECONDS = 0.2
        frame = Frame("b", "s", "e", "g", 1, 0, 0, 1.0, 4, 4, bytes(48))
        try:
            with pytest.raises(VisionError, match="ocr_processing_failed"):
                await worker.analyze(frame, initial_profiles()[1])
            assert process.returncode is not None
            assert tree.processes == [] and worker.process is None
        finally:
            await worker.close()

    asyncio.run(exercise())
