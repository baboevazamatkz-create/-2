"""Operator-only account provisioning. Password is never a command argument."""

import argparse
import getpass
import os
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
os.umask(0o077)
from fastapi import HTTPException

from server import auth


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("create", "disable"))
    parser.add_argument("username")
    args = parser.parse_args()
    try:
        auth.require_mode()
        if args.action == "disable":
            auth.disable_account(args.username)
            print("Аккаунт отключён, сессии отозваны")
            return 0
        if not sys.stdin.isatty():
            parser.error("Для ввода пароля нужен локальный терминал")
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                password = getpass.getpass("Пароль (не отображается): ")
                if password != getpass.getpass("Повторите пароль: "):
                    parser.error("Пароли не совпадают")
        except getpass.GetPassWarning:
            parser.error("Безопасный ввод пароля недоступен.")
        auth.create_account(args.username, password)
        print("Аккаунт создан. Вход только с указанными данными.")
        return 0
    except HTTPException as exc:
        print(exc.detail, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
