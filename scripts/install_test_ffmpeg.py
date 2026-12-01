"""Install a hash-pinned Windows FFmpeg build only in the CI temp directory."""

import hashlib
import os
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

URL = "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip"
SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"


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
    github_env = os.environ.get("GITHUB_ENV")
    if github_env:
        with Path(github_env).open("a", encoding="utf-8") as target:
            target.write(f"VOLLEYCUTS_TEST_FFMPEG_DIR={output}\n")
    print(f"FFmpeg 9.1 and FFprobe prepared; archive SHA-256 verified in {output}")


if __name__ == "__main__":
    main()
