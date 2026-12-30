"""Optional local semantic field proposal; no documents or model tool execution.

Operator enables a pinned runtime and user opts in per project. Model may
suggest only canonical field keys and exact spans of the user's own question.
"""

import json
import os
import signal
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from threading import BoundedSemaphore
from contextvars import ContextVar
from contextlib import contextmanager
from time import monotonic

from pydantic import BaseModel, ConfigDict, Field, ValidationError

ROOT = Path(__file__).resolve().parents[1]
BINARY_SHA = "7119bef261611b26f326f7c4da4dc3fdeb7bb28e2faf1ec392bda7b21215ef52"
BUNDLE_SHA = "20bc773e5520fd593df1cd7f51d9845f4b7e565296fbda940db739727358ba83"
BUNDLE_NAME = "llama-b13368-bin-ubuntu-x64.tar.gz"
WIN_BINARY_SHA = "3bea3a2ed9a75a57daeb5148886d4811fe62d45f4d12d851750e0a0fcfcc995d"
WIN_BUNDLE_SHA = "6ddc1b22f4d41c191097cb1474e6ccc64d76f006c2b178cb04c61e64cddc103f"
WIN_BUNDLE_NAME = "llama-b13368-bin-win-cpu-x64.zip"
MODEL_SHA = "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5"
# ggml-org/Qwen3-1.7B-GGUF at daeb8e2d528a760970442092f6bf1e55c3b659eb,
# Apache-2.0 quantization of official Qwen/Qwen3-1.7B. Never accept arbitrary
# locally supplied model bytes simply because the filename matches.
CHAT_MODEL_SHA = "d2387ca2dbfee2ffabce7120d3770dadca0b293052bc2f0e138fdc940d9bc7b5"
CHAT_MODEL_BYTES = 1282439264
CHAT_MODEL_FILENAME="Qwen3-1.7B-Q4_K_M.gguf"
CHAT_MODES={"fields","chat_intent","chat_presentation","grounded_answer"}

FIELDS = (
    "Требуется",
    "Поставщик",
    "Сертификат",
    "Протокол",
    "Партия",
    "Дата работ",
    "Чертёж",
    "Лист",
    "Редакция",
    "Исполнительная схема",
    "Объём",
    "Материал",
    "Участок",
    "Оси",
    "Отметка",
    "Конструкция",
    "Опора",
    "Фундамент",
    "Единица",
)
SCHEMA = {
    "type": "object",
    "properties": {
        "mentions": {
            "type": "array",
            "maxItems": 4,
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "enum": list(FIELDS)},
                    "phrase": {"type": "string", "minLength": 1, "maxLength": 160},
                },
                "required": ["key", "phrase"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["mentions"],
    "additionalProperties": False,
}
WORKERS = BoundedSemaphore(1)
_INTERACTIVE_DEADLINE = ContextVar("bis_interactive_deadline", default=None)
_EXECUTED_MODEL = ContextVar("bis_executed_local_model", default=None)


@contextmanager
def interactive_budget(enabled, seconds=55):
    token = _INTERACTIVE_DEADLINE.set(monotonic()+max(1,min(90,seconds)) if enabled else None)
    model_token = _EXECUTED_MODEL.set(None)
    try:
        yield
    finally:
        _INTERACTIVE_DEADLINE.reset(token)
        _EXECUTED_MODEL.reset(model_token)


def remaining():
    value=_INTERACTIVE_DEADLINE.get()
    return None if value is None else value-monotonic()


def require_time():
    left=remaining()
    if left is not None and left <= 0:
        raise TimeoutError("interactive local model budget exhausted")
    return left
METHOD = "Локальная Qwen · проверенный план и подтверждённые источники"


class ProposedField(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    key: str
    phrase: str = Field(min_length=1, max_length=160)


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mentions: list[ProposedField] = Field(max_length=4)


def paths():
    directory = os.environ.get("BIS_LOCAL_LLM_DIR")
    if sys.platform not in {"linux", "win32"} or not directory:
        return None
    windows = sys.platform == "win32"
    if windows and os.environ.get("BIS_WINDOWS_PILOT") != "1":
        return None
    try:
        base = Path(directory).expanduser().resolve(strict=True)
        runtime = base / ("llama-b13368-win" if windows else "llama-b13368")
        raw_binary = runtime / ("llama-completion.exe" if windows else "llama-completion")
        raw_model = base / "qwen3.gguf"
        if runtime.is_symlink() or raw_binary.is_symlink() or raw_model.is_symlink():
            return None
        binary = raw_binary.resolve(strict=True)
        model = raw_model.resolve(strict=True)
        if not binary.is_relative_to(base) or not model.is_relative_to(base):
            return None
        if (
            not binary.is_file()
            or not model.is_file()
            or model.stat().st_size != 2497280256
        ):
            return None
        return binary, model
    except OSError:
        return None


# The pinned Windows runtime contains more than 50 individual files, plus
# the binary bundle and the multi-GB model. Keep a complete stat-identity
# snapshot cached, while retaining hash verification after any change.
@lru_cache(maxsize=256)
def file_hash(path, identity):
    with path.open("rb") as f:
        return sha256_file(f)


def sha256_file(stream):
    h = sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        require_time()
        h.update(chunk)
    return h.hexdigest()


def verified(path, expected):
    s = path.stat()
    return (
        file_hash(path, (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns))
        == expected
    )


@lru_cache(maxsize=3)
def runtime_manifest(bundle, identity):
    # Bundle bytes match the release checksum. Verify the runtime directory,
    # including every shared library, before invoking the worker.
    if not verified(bundle, BUNDLE_SHA):
        return None
    expected = {}
    with tarfile.open(bundle, "r:gz") as archive:
        for member in archive.getmembers():
            name = Path(member.name)
            if name == Path("llama-b13368") and member.isdir():
                continue
            if len(name.parts) != 2 or name.parts[0] != "llama-b13368":
                return None
            if member.isreg():
                stream = archive.extractfile(member)
                if stream is None:
                    return None
                with stream:
                    expected[name.name] = ("file", sha256_file(stream))
            elif member.issym() and Path(member.linkname).name == member.linkname:
                expected[name.name] = ("link", member.linkname)
            else:
                return None
    return expected


@lru_cache(maxsize=3)
def windows_runtime_manifest(bundle, identity):
    if not verified(bundle, WIN_BUNDLE_SHA):
        return None
    expected = {}
    with zipfile.ZipFile(bundle) as archive:
        for member in archive.infolist():
            name = member.filename
            mode = member.external_attr >> 16
            if (
                not name or name in (".", "..") or "/" in name or "\\" in name
                or ":" in name or member.is_dir()
                or (mode & 0o170000) == 0o120000
                or name.casefold() in {key.casefold() for key in expected}
            ):
                return None
            with archive.open(member) as stream:
                expected[name] = ("file", sha256_file(stream))
    return expected


def verify_runtime(binary, model, expected_model=MODEL_SHA):
    windows = sys.platform == "win32"
    bundle = binary.parent.parent / (WIN_BUNDLE_NAME if windows else BUNDLE_NAME)
    if bundle.is_symlink() or not bundle.is_file() or model.is_symlink():
        return False
    s = bundle.stat()
    expected = (windows_runtime_manifest if windows else runtime_manifest)(
        bundle, (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    )
    if not expected or {p.name for p in binary.parent.iterdir()} != set(expected):
        return False
    for name, (kind, identity) in expected.items():
        path = binary.parent / name
        if kind == "link":
            if (
                not path.is_symlink()
                or os.readlink(path) != identity
                or not path.resolve().is_relative_to(binary.parent)
            ):
                return False
        elif path.is_symlink() or not path.is_file() or not verified(path, identity):
            return False
    return verified(binary, WIN_BINARY_SHA if windows else BINARY_SHA) and verified(model, expected_model)


def chat_paths():
    """Optional smaller pinned model; the verified runtime is still shared."""
    base = paths()
    if not base:
        return None
    binary, standard = base
    override=os.environ.get("BIS_LOCAL_CHAT_MODEL_FILE")
    try:
        raw=Path(override).expanduser() if override else standard.parent / CHAT_MODEL_FILENAME
        if raw.is_symlink() or not raw.is_file() or raw.stat().st_size != CHAT_MODEL_BYTES:
            return None
        model=raw.resolve(strict=True)
        # Default candidate must stay beneath the model directory. An explicit
        # operator path may locate a test file elsewhere, but hash is mandatory.
        if not override and not model.is_relative_to(standard.parent):
            return None
        return binary,model
    except OSError:
        return None


def executed_model_name():
    """The model that actually returned bytes in this request, not a setting."""
    return _EXECUTED_MODEL.get()


def chat_model_name():
    return "Qwen3-1.7B Q4_K_M" if chat_paths() else "Qwen3-4B" if paths() else ""


def available():
    # Only installation readiness; real integrity is checked prior to execution.
    return paths() is not None


def verify_installation():
    config = paths()
    if not config:
        return False
    try:
        return verify_runtime(*config)
    except (OSError, ValueError, tarfile.TarError, zipfile.BadZipFile):
        return False


def validate(query, raw):
    """Exact, unique user spans; no model-created keys, facts or commands."""
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > 16384:
        return []
    # Completion CLI adds this exact marker after its constrained JSON.
    raw = raw.strip()
    if raw.endswith("[end of text]"):
        raw = raw[: -len("[end of text]")].strip()

    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def bad_constant(_):
        raise ValueError("nonfinite JSON")

    try:
        value = json.loads(
            raw, object_pairs_hook=unique_keys, parse_constant=bad_constant
        )
        proposed = Proposal.model_validate(value)
    except (ValidationError, ValueError, RecursionError):
        return []
    result, keys = [], set()
    for item in proposed.mentions:
        if item.key not in FIELDS or item.key in keys:
            return []
        phrase = item.phrase
        start = query.find(phrase)
        if start < 0 or query.find(phrase, start + 1) >= 0 or not phrase.strip():
            return []
        end = start + len(phrase)
        if any(ord(c) < 32 for c in phrase):
            return []
        # Do not treat a fragment of an unrelated word as a semantic mention.
        if (start and query[start - 1].isalnum() and phrase[0].isalnum()) or (
            end < len(query) and query[end].isalnum() and phrase[-1].isalnum()
        ):
            return []
        if any(start < prev[2] and prev[1] < end for prev in result):
            return []
        keys.add(item.key)
        result.append((item.key, start, end))
    return sorted(result, key=lambda item: item[1])


def complete(prompt_text, schema_value, mode="fields"):
    """One verified, resource-limited worker; callers validate output separately."""
    if (
        mode not in {"fields", "forms", "excerpts", "correspondence", "drafting", "drafting_compact", "field_hints", "chat_intent", "chat_presentation", "grounded_answer"}
        or len(prompt_text) > 3000
    ):
        return ""
    smaller=chat_paths() if mode in CHAT_MODES else None
    config = smaller or paths()
    if not config or not WORKERS.acquire(blocking=False):
        return ""
    try:
        binary, model = config
        require_time()
        # A present but corrupted smaller model is rejected, never run.
        # If unavailable, preserved 4B follows the original pinned path.
        if not (verify_runtime(binary, model, CHAT_MODEL_SHA) if smaller else verify_runtime(binary, model)):
            return ""
        require_time()
        with tempfile.TemporaryDirectory(prefix="bis-local-intent-") as folder:
            path = Path(folder)
            prompt, schema, output = (
                path / "question.txt",
                path / "schema.json",
                path / "result.txt",
            )
            prompt.write_bytes(prompt_text.encode("utf-8"))
            schema.write_bytes(json.dumps(schema_value, ensure_ascii=False).encode("utf-8"))
            # Only known variables reach the worker, no provider tokens or user data in argv.
            env = {
                "PATH": "/usr/bin:/bin",
                "LANG": "C.UTF-8",
                "HOME": str(path),
                "TMPDIR": str(path),
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            windows = sys.platform == "win32"
            if windows:
                system = os.environ.get("SystemRoot", r"C:\Windows")
                env = {
                    "SystemRoot": system,
                    "WINDIR": system,
                    "PATH": str(Path(system) / "System32"),
                    "TEMP": str(path),
                    "TMP": str(path),
                    "USERPROFILE": str(path),
                    "PYTHONUTF8": "1",
                    "PYTHONDONTWRITEBYTECODE": "1",
                }
            with output.open("wb") as f:
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "scripts.local_model_worker",
                        str(binary),
                        str(model),
                        str(prompt),
                        str(schema),
                        mode,
                    ],
                    cwd=ROOT,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=f,
                    stderr=subprocess.DEVNULL,
                    start_new_session=not windows,
                    close_fds=True,
                )
                try:
                    # The compact selection must not occupy an interactive
                    # request as long as free-text generation on a slow CPU.
                    # Its verified output is at most a handful of short IDs.
                    wall = 95 if windows and mode == "drafting_compact" else 150 if windows else 90
                    left=remaining()
                    if left is not None:
                        wall=max(0.1,min(wall,left))
                    returncode = process.wait(timeout=wall)
                except subprocess.TimeoutExpired:
                    try:
                        process.kill() if windows else os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()
                    return ""
            if returncode != 0 or output.stat().st_size > 16384:
                return ""
            raw=output.read_text("utf-8")
            if raw.strip():
                _EXECUTED_MODEL.set("Qwen3-1.7B Q4_K_M" if smaller else "Qwen3-4B")
            return raw
    except (OSError, ValueError, tarfile.TarError, zipfile.BadZipFile, subprocess.TimeoutExpired):
        return ""
    finally:
        WORKERS.release()


def propose(query):
    if not isinstance(query, str) or not query.strip() or len(query) > 600:
        return []
    return validate(query, complete(query, SCHEMA))
