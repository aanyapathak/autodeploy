"""Supported server entrypoint: python -m platform.server."""
import argparse
import os

from platform.api import create_platform_app
import uvicorn


def main():
    parser = argparse.ArgumentParser(description="Run LaunchControl control plane server")
    parser.add_argument("--host", default=os.getenv("LAUNCHCONTROL_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("LAUNCHCONTROL_PORT", "8000")))
    args = parser.parse_args()
    app = create_platform_app()
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
