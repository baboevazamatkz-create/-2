"""Launch a loopback account pilot on Linux or explicitly opted-in Windows."""

import argparse
import os
import socket
import sys
from pathlib import Path

from acceptance import offline

ROOT = Path(__file__).resolve().parents[1]
PILOT_DB = ROOT / ".data" / ("account-pilot-win.sqlite3" if sys.platform == "win32" else "account-pilot.sqlite3")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    account = commands.add_parser("account", help="Create or disable a local account")
    account.add_argument("action", choices=("create", "disable"))
    account.add_argument("username")
    account.add_argument("--windows-pilot", action="store_true")
    serve = commands.add_parser("serve", help="Start the local offline pilot")
    serve.add_argument("--port", type=int, default=3115)
    serve.add_argument("--windows-pilot", action="store_true")
    serve.add_argument(
        "--lexical", action="store_true", help="Disable the local E5 index"
    )
    args = parser.parse_args()
    if sys.platform not in {"linux", "win32"} or (
        sys.platform == "win32" and not args.windows_pilot
    ):
        parser.error("Нужен Linux или Windows с явным --windows-pilot (только учебные данные)")
    if sys.platform != "win32" and args.windows_pilot:
        parser.error("--windows-pilot предназначен только для Windows")
    if sys.platform == "win32":
        # Windows has no seccomp. Account mode forbids provider/MCP routes,
        # but native parsing has no OS-level network/filesystem isolation.
        os.environ["BIS_WINDOWS_PILOT"] = "1"
        os.environ["PYTHONUTF8"] = "1"
        print("Windows: локальный учебный пилот. Нет изоляции сети seccomp. Только вымышленные данные.", flush=True)
    else:
        os.environ.pop("BIS_WINDOWS_PILOT", None)
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    os.umask(0o077)
    os.environ.update(
        BIS_LAB="0",
        BIS_ACCEPTANCE="0",
        BIS_AUTH_MODE="account",
        STROYSVOD_DB=str(PILOT_DB),
    )
    # Bind only loopback. On Linux, install the IP socket filter before API imports.
    if args.mode == "account":
        if sys.platform == "linux":
            offline()
        from account import main as account_main

        sys.argv = [sys.argv[0], args.action, args.username]
        return account_main()
    if not 1024 <= args.port <= 65535:
        parser.error("Порт должен быть от 1024 до 65535")
    if not (ROOT / "dist/index.html").is_file():
        parser.error("Сначала выполните npm run build")
    listener = socket.create_server(("127.0.0.1", args.port))
    with listener:
        if sys.platform == "linux":
            offline()
        from server import auth, knowledge

        if args.lexical:
            knowledge.MODEL = ROOT / ".data/disabled"
        elif not knowledge.semantic_enabled():
            parser.error(
                "Сначала установите E5 или выберите --lexical"
            )
        auth.require_ready()  # Before URL announcement (and after Linux network filter).
        import uvicorn

        print(f"Локальный BIS: http://127.0.0.1:{args.port}/", flush=True)
        config = uvicorn.Config(
            "server.main:app", access_log=False, proxy_headers=False, host="127.0.0.1", port=args.port
        )
        uvicorn.Server(config).run(sockets=[listener])
    return 0


if __name__ == "__main__":
    sys.exit(main())
