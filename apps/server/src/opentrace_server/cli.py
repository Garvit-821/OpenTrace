"""`opentrace-server`: run the API (and, as they land, migrations, workers and the scheduler)."""

from __future__ import annotations

import argparse
import json
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="opentrace-server", description="OpenTrace self-hosted server")
    sub = parser.add_subparsers(dest="command", required=True)
    api = sub.add_parser("api", help="serve the HTTP API")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8000)
    sub.add_parser("openapi", help="print the OpenAPI document")
    args = parser.parse_args(argv)

    if args.command == "api":
        import uvicorn

        uvicorn.run("opentrace_server.app:create_app", factory=True, host=args.host, port=args.port, log_config=None)
        return 0
    from opentrace_server.app import create_app

    print(json.dumps(create_app().openapi(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
