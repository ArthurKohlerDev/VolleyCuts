"""Start the local server."""

import sys

import uvicorn

from volleycuts.core.config import load_settings
from volleycuts.web.app import create_app


def main() -> None:
    try:
        settings = load_settings()
        uvicorn.run(create_app(settings), host=settings.host, port=settings.port, access_log=False)
    except Exception:
        # Do not let configuration or server exceptions expose their values or traceback.
        print("Application failed to start or run", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
