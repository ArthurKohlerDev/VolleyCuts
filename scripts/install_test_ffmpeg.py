"""Install a hash-pinned Windows FFmpeg build only in the CI temp directory."""

import hashlib
import os
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

URL = (
    "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/"
    "autobuild-2026-11-30-12-45/ffmpeg-n8.1.3-1018-g945159fc5b-win64-gpl-8.1.zip"
)
SHA256 = "69f58130894c67902d03a475cc3faec8ed621118f803b32a954d430035762264"


def main() -> None:
    output = Path(tempfile.mkdtemp(prefix="volleycuts-ffmpeg-"))
    archive = output / "bundle.zip"
    with urllib.request.urlopen(URL, timeout=120) as response, archive.open("wb") as dest:
        shutil.copyfileobj(response, dest, length=1024 * 1024)
    with archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != SHA256:
            raise RuntimeError("FFmpeg archive hash mismatch")
    with zipfile.ZipFile(archive) as bundle:
        for name in ("ffmpeg.exe", "ffprobe.exe"):
            entries = [
                entry for entry in bundle.infolist() if entry.filename.endswith("/bin/" + name)
            ]
            if len(entries) != 1:
                raise RuntimeError("FFmpeg archive has unexpected contents")
            with bundle.open(entries[0]) as source, (output / name).open("wb") as dest:
                shutil.copyfileobj(source, dest, length=1024 * 1024)
    with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf-8") as target:
        target.write(f"VOLLEYCUTS_TEST_FFMPEG_DIR={output}\n")
    print("FFmpeg and FFprobe prepared; archive SHA-256 verified")


if __name__ == "__main__":
    main()
