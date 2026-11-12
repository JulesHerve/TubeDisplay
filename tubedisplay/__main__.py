"""Run the TubeDisplay API server: `python -m tubedisplay`."""

from __future__ import annotations

import argparse
import logging

import uvicorn

from .api import create_app
from .config import load_settings


def main() -> None:
    parser = argparse.ArgumentParser(description="TfL status/arrivals backend for a display")
    parser.add_argument("--config", help="path to config.yaml (default: ./config.yaml)")
    parser.add_argument("--host", help="override host from config")
    parser.add_argument("--port", type=int, help="override port from config")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings(args.config)
    if args.host:
        settings.host = args.host
    if args.port:
        settings.port = args.port
    if not settings.app_key:
        logging.getLogger("tubedisplay").info("no TFL_APP_KEY set; using anonymous TfL access")

    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
