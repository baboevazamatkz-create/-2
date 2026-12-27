"""Run the isolated Linux acceptance profile or its API suite, without outbound IP."""

import argparse
import ctypes as c
import errno
import os
from pathlib import Path
import socket
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


def offline():
    # Apply before creating worker threads. Children (including parsers) inherit
    # the filter. AF_UNIX remains available to asyncio's internal socketpair.
    lib = c.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [c.c_uint32]
    lib.seccomp_init.restype = c.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [c.c_char_p]
    lib.seccomp_load.argtypes = lib.seccomp_release.argtypes = [c.c_void_p]
    lib.seccomp_rule_add_array.argtypes = [
        c.c_void_p,
        c.c_uint32,
        c.c_int,
        c.c_uint,
        c.c_void_p,
    ]

    class Comparison(c.Structure):
        _fields_ = [
            ("arg", c.c_uint),
            ("op", c.c_int),
            ("a", c.c_uint64),
            ("b", c.c_uint64),
        ]

    ctx = lib.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    if not ctx:
        raise RuntimeError("Не удалось создать фильтр seccomp")
    try:
        syscall = lib.seccomp_syscall_resolve_name(b"socket")
        for family in (socket.AF_INET, socket.AF_INET6):
            match = Comparison(0, 4, family, 0)  # SCMP_CMP_EQ
            if lib.seccomp_rule_add_array(
                ctx, 0x50000 | errno.EPERM, syscall, 1, c.byref(match)
            ):
                raise RuntimeError("Не удалось настроить сетевой запрет")
        if lib.seccomp_load(ctx):
            raise RuntimeError("Не удалось включить сетевой запрет")
    finally:
        lib.seccomp_release(ctx)
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            socket.socket(family).close()
        except PermissionError:
            continue
        raise RuntimeError("Сетевой запрет не сработал")
    print("seccomp включён. Создание сокетов IPv4 и IPv6 запрещено.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["test", "serve"])
    parser.add_argument(
        "--cloud", action="store_true", help="Только за закрытым шлюзом Cloud"
    )
    parser.add_argument("--lexical", action="store_true", help="Без E5")
    args = parser.parse_args()
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    os.umask(0o077)
    os.environ["BIS_LAB"] = "0"
    os.environ["BIS_ACCEPTANCE"] = "0"
    os.environ["BIS_AUTH_MODE"] = "local"
    if args.mode == "serve":
        if not (ROOT / "dist/index.html").is_file():
            parser.error("Сначала выполните npm run build")
        os.environ["BIS_ACCEPTANCE"] = "1"
        os.environ["BIS_AUTH_MODE"] = "demo"
        os.environ["STROYSVOD_DB"] = str(ROOT / ".data/acceptance-v1.sqlite3")
        # One pre-bound listening socket. No application code runs before the filter.
        listener = socket.create_server(
            ("0.0.0.0" if args.cloud else "127.0.0.1", 3000)
        )
    offline()
    from server import knowledge

    if args.lexical:
        knowledge.MODEL = ROOT / ".data/disabled"
    elif not knowledge.semantic_enabled():
        parser.error("Сначала выполните sh scripts/semantic.sh или выберите --lexical")
    print("E5" if knowledge.semantic_enabled() else "Текстовый поиск", flush=True)
    if args.mode == "test":
        suite = unittest.defaultTestLoader.discover(
            "tests", pattern="test_independent.py"
        )
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return int(not result.testsRun or not result.wasSuccessful())

    import uvicorn

    config = uvicorn.Config("server.main:app", access_log=False, proxy_headers=False)
    with listener:
        uvicorn.Server(config).run(sockets=[listener])
    return 0


if __name__ == "__main__":
    sys.exit(main())
