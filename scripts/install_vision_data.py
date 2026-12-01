"""Fetch the official, immutable English Tesseract model with SHA-256 verification."""

import argparse
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import urllib.request

COMMIT = "e2aad9b983032bb1beff9133104a67cdbb87ca4d"
URL = f"https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/{COMMIT}/eng.traineddata"
SHA256 = "8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba"


def install(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "eng.traineddata"
    if target.exists():
        if hashlib.sha256(target.read_bytes()).hexdigest() != SHA256:
            raise RuntimeError("Existing OCR model does not match the pinned model")
        return
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=directory, prefix="ocr-", suffix=".part", delete=False
        ) as dest:
            temporary = Path(dest.name)
            total = 0
            digest = hashlib.sha256()
            with urllib.request.urlopen(URL, timeout=60) as response:
                while part := response.read(65536):
                    total += len(part)
                    if total > 20 * 1024 * 1024:
                        raise RuntimeError("OCR model exceeds size limit")
                    digest.update(part)
                    dest.write(part)
        if digest.hexdigest() != SHA256:
            raise RuntimeError("OCR model hash mismatch")
        # A hard-link publication fails if another process already created the target.
        os.link(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--directory",
        type=Path,
        default=Path(
            os.environ.get("VOLLEYCUTS_TESSDATA_DIR", str(Path(sys.prefix) / "share" / "tessdata"))
        ),
    )
    directory = parser.parse_args().directory
    install(directory)
    if github_env := os.environ.get("GITHUB_ENV"):
        with Path(github_env).open("a", encoding="utf-8") as stream:
            stream.write(f"VOLLEYCUTS_TESSDATA_DIR={directory.absolute()}\n")
    print("Official English OCR model prepared; SHA-256 verified")


if __name__ == "__main__":
    main()
