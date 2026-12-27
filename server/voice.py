"""Local Russian ASR. No file storage, provider calls or automatic execution."""

import json
import re
from functools import lru_cache
from pathlib import Path
from threading import Lock

from .projects import require

PATH = Path(__file__).resolve().parents[1] / ".data/vosk-model-small-ru-0.22"
lock = Lock()


@lru_cache(maxsize=1)
def model():
    from vosk import Model, SetLogLevel

    SetLogLevel(-1)
    return Model(str(PATH))


def transcribe(pcm):
    require(
        8000 <= len(pcm) <= 16000 * 2 * 45 and len(pcm) % 2 == 0,
        "Продолжительность записи от 0,25 до 45 секунд",
        422,
    )
    require(PATH.is_dir(), "Не установлена русская модель Vosk", 503)
    from vosk import KaldiRecognizer

    with lock:
        rec = KaldiRecognizer(model(), 16000)
        parts = []
        for i in range(0, len(pcm), 8000):
            if rec.AcceptWaveform(pcm[i : i + 8000]):
                parts.append(json.loads(rec.Result())["text"])
        parts.append(json.loads(rec.FinalResult())["text"])
    text = " ".join(filter(None, parts))
    require(text, "Не удалось разобрать речь. Повторите запись.", 422)
    return re.sub(r"\bа о с (?:эр|р)\b", "АОСР", text)[:600]
