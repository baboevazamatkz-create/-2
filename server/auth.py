"""Local operator-provisioned accounts, separate from anonymous demo credentials."""

import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import time
from threading import BoundedSemaphore

from pydantic import Field, SecretStr

from .projects import ROLES, Model, now, require, uid

LAB = os.environ.get("BIS_LAB") == "1"
ACCEPTANCE = os.environ.get("BIS_ACCEPTANCE") == "1"
MODE = os.environ.get("BIS_AUTH_MODE", "demo" if LAB or ACCEPTANCE else "local")
if MODE not in {"local", "demo", "account"}:
    raise RuntimeError("Некорректный режим BIS_AUTH_MODE")
if (MODE == "demo") != bool(LAB or ACCEPTANCE):
    raise RuntimeError(
        "Учебный режим требует явного BIS_LAB или BIS_ACCEPTANCE; режим аккаунтов совместим только с отдельной базой"
    )
if MODE == "account":
    os.umask(0o077)

KDF = "scrypt-n65536-r8-p1-dk32-v1"
SESSION_PREFIX = "bis_account_"
TTL = 12 * 60 * 60
WINDOW = 15 * 60
NAME_LIMIT = 6
PEER_LIMIT = 30
GLOBAL_LIMIT = 120
WORKERS = BoundedSemaphore(2)
DUMMY_SALT = b"\x00" * 32
DUMMY_HASH = b"\x00" * 32


class Login(Model):
    username: str = Field(min_length=1, max_length=64)
    password: SecretStr = Field(min_length=1, max_length=128)


def localhost(peer):
    if not peer:
        return False
    try:
        return ipaddress.ip_address(peer).is_loopback
    except ValueError:
        return False


def normalize(username):
    if not username.isascii():
        return ""
    value = username.strip().lower()
    return (
        value
        if re.fullmatch(r"[a-z0-9][a-z0-9_.-]{2,63}", value, flags=re.ASCII)
        else ""
    )


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**16,
        r=8,
        p=1,
        maxmem=128 * 1024 * 1024,
        dklen=32,
    )


def require_mode():
    require(MODE == "account", "Вход в аккаунт не включён", 404)


def create_account(username, password):
    from .storage import database

    require_mode()
    name = normalize(username)
    require(name, "Имя: 3–64 латинских символа, цифры, точка, дефис или подчёркивание")
    require(12 <= len(password) <= 128, "Пароль должен содержать от 12 до 128 символов")
    salt = secrets.token_bytes(32)
    hashed = password_hash(password, salt)
    owner = "acct_" + uid()
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        require(
            not con.execute(
                "SELECT 1 FROM accounts WHERE username=?", (name,)
            ).fetchone(),
            "Аккаунт уже существует",
            409,
        )
        con.execute("INSERT INTO owners VALUES (?,?,?)", (owner, ROLES[0], ""))
        con.execute(
            "INSERT INTO accounts(id,username,salt,password_hash,kdf,created) VALUES (?,?,?,?,?,?)",
            (owner, name, salt, hashed, KDF, now()),
        )
    return owner


def disable_account(username):
    from .storage import database

    require_mode()
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT id FROM accounts WHERE username=?", (normalize(username),)
        ).fetchone()
        require(row, "Аккаунт не найден", 404)
        con.execute("UPDATE accounts SET disabled=1 WHERE id=?", (row["id"],))
        stamp = int(time.time())
        con.execute(
            "UPDATE account_sessions SET revoked=? WHERE owner=? AND revoked IS NULL",
            (stamp, row["id"]),
        )
        con.execute(
            "UPDATE project_collaboration SET state='revoked',closed=? WHERE (owner=? OR member=?) AND state IN ('pending','accepted')",
            (stamp, row["id"], row["id"]),
        )
        con.execute(
            "UPDATE collaboration_codes SET consumed=? WHERE owner=? AND consumed IS NULL",
            (stamp, row["id"]),
        )


def require_ready():
    if MODE != "account":
        return
    from .storage import database

    with database() as con:
        if not con.execute(
            "SELECT 1 FROM accounts WHERE disabled=0 LIMIT 1"
        ).fetchone():
            raise RuntimeError(
                "Сначала оператор должен создать аккаунт; регистрация через сеть отключена"
            )


def reserve_attempt(con, name, peer):
    window = int(time.time()) // WINDOW
    buckets = [
        (digest("name:" + (name or "<invalid>")), NAME_LIMIT),
        (digest("peer:" + (peer or "<unknown>")), PEER_LIMIT),
        (digest("all"), GLOBAL_LIMIT),
    ]
    con.execute("DELETE FROM login_limits WHERE window<?", (window - 1,))
    for key, limit in buckets:
        row = con.execute(
            "SELECT attempts FROM login_limits WHERE window=? AND bucket=?",
            (window, key),
        ).fetchone()
        require(
            not row or row["attempts"] < limit,
            "Слишком много попыток входа. Повторите позже.",
            429,
        )
    for key, _ in buckets:
        con.execute(
            "INSERT INTO login_limits(window,bucket,attempts) VALUES (?,?,1) ON CONFLICT(window,bucket) DO UPDATE SET attempts=attempts+1",
            (window, key),
        )


def login(username, password, peer):
    from .storage import database

    require_mode()
    name = normalize(username)
    # Charge every attempt before expensive work; transaction ends before scrypt.
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        reserve_attempt(con, name, peer)
        row = con.execute("SELECT * FROM accounts WHERE username=?", (name,)).fetchone()
        account = dict(row) if row else None
    valid = bool(account and not account["disabled"] and account["kdf"] == KDF)
    if not WORKERS.acquire(blocking=False):
        require(False, "Сервис входа занят. Повторите позже.", 429)
    try:
        supplied = password_hash(password, account["salt"] if valid else DUMMY_SALT)
        expected = account["password_hash"] if valid else DUMMY_HASH
        match = hmac.compare_digest(supplied, expected)
    except (ValueError, MemoryError):
        require(False, "Сервис входа недоступен", 503)
    finally:
        WORKERS.release()
    require(valid and match, "Неверное имя или пароль", 401)
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        live = con.execute(
            "SELECT * FROM accounts WHERE id=?", (account["id"],)
        ).fetchone()
        require(
            live
            and not live["disabled"]
            and live["kdf"] == KDF
            and hmac.compare_digest(live["password_hash"], expected)
            and hmac.compare_digest(live["salt"], account["salt"]),
            "Неверное имя или пароль",
            401,
        )
        token = SESSION_PREFIX + secrets.token_urlsafe(32)
        created = int(time.time())
        expires = created + TTL
        con.execute(
            "INSERT INTO account_sessions(digest,owner,created,expires) VALUES (?,?,?,?)",
            (digest(token), live["id"], created, expires),
        )
        # Keep recent revoked/expired rows for operator investigation, not unlimited history.
        con.execute(
            "DELETE FROM account_sessions WHERE expires<?", (created - 30 * 86400,)
        )
    return token, account["id"], expires


def session_identity(token):
    from .storage import database

    require(
        MODE == "account" and token.startswith(SESSION_PREFIX) and len(token) <= 128,
        "Войдите в аккаунт",
        401,
    )
    with database() as con:
        row = con.execute(
            """SELECT s.owner FROM account_sessions s JOIN accounts a ON a.id=s.owner
          WHERE s.digest=? AND s.revoked IS NULL AND s.expires>? AND a.disabled=0""",
            (digest(token), int(time.time())),
        ).fetchone()
        require(row, "Войдите в аккаунт", 401)
        return row["owner"]


def revoke(token, owner, *, all_sessions=False):
    from .storage import database

    require_mode()
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        if all_sessions:
            con.execute(
                "UPDATE account_sessions SET revoked=? WHERE owner=? AND revoked IS NULL",
                (int(time.time()), owner),
            )
        else:
            con.execute(
                "UPDATE account_sessions SET revoked=? WHERE owner=? AND digest=? AND revoked IS NULL",
                (int(time.time()), owner, digest(token)),
            )
