"""Start the local server."""

import uvicorn

from volleycuts.core.config import load_settings
from volleycuts.web.app import create_app


def main() -> None:
    settings = load_settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, access_log=False)


if __name__ == "__main__":
    main()
