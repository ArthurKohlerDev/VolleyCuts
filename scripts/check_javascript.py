"""Syntax-check inline dashboard JavaScript with Node without exposing source output."""

import re
import subprocess
import tempfile
from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    scripts = []
    for source in (root / "src" / "volleycuts" / "web").glob("*.py"):
        scripts.extend(
            (source.name, body)
            for body in re.findall(
                r"<script>(.*?)</script>", source.read_text(encoding="utf-8"), re.S
            )
        )
    for source in (root / "src" / "volleycuts" / "web" / "static").glob("*.js"):
        scripts.append((source.name, source.read_text(encoding="utf-8")))
    with tempfile.TemporaryDirectory(prefix="volleycuts-js-") as temporary:
        for index, (module, body) in enumerate(scripts):
            path = Path(temporary) / f"inline-{index}.js"
            path.write_text(body, encoding="utf-8")
            try:
                subprocess.run(
                    ["node", "--check", str(path)],
                    cwd=root,
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                )
            except (OSError, subprocess.SubprocessError):
                raise SystemExit(f"JavaScript syntax check failed in {module}") from None
    print(f"Validated {len(scripts)} inline JavaScript blocks")


if __name__ == "__main__":
    main()
