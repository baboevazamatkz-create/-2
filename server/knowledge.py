"""Hybrid retrieval over one authorised project. Never send data to an external API."""

import math
import os
import re
from collections import Counter, OrderedDict
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from threading import Lock

from .documents import confirmed, fact_reference

MODEL = Path(__file__).resolve().parents[1] / ".data/e5"
LOCK = Lock()
CACHE = OrderedDict()
HEALTH_LOCK = Lock()
_HEALTH = (None, False)
_FAILED = None
E5_DIM = 384


class SemanticUnavailable(RuntimeError):
    """Optional local E5 cannot be used; callers may use lexical search."""


def model_signature():
    try:
        files = [MODEL / "model_quantized.onnx", MODEL / "tokenizer.json"]
        stats = [f.stat() for f in files]
        if not all(f.is_file() and st.st_size > 0 for f, st in zip(files, stats)):
            return None
        return tuple((str(f), st.st_size, st.st_mtime_ns, st.st_ino) for f, st in zip(files, stats))
    except OSError:
        return None
PRIVATE_FIELDS = {"Контакты", "Подписант", "Адресат", "Реквизиты", "ФИО"}
HIDDEN = re.compile(
    r"\S+@\S+|(?<!\w)(?:\+?\d[\d \-()]*){8,}(?!\w)|\b[А-ЯЁ]\.\s*[А-ЯЁ]\.\s*[А-ЯЁ][а-яё]+|\b[А-ЯЁ][а-яё]+\s+[А-ЯЁ]\.\s*[А-ЯЁ]\."
)


def mask(text):
    """Partial masking of common contact fields. Original remains visible to its owner."""
    return HIDDEN.sub("[данные]", text)


def terms(text):
    return Counter(
        w[i : i + 3]
        for w in re.findall(r"[\w-]{3,}", text.lower())
        for i in range(len(w) - 2)
    )


def contextual_text(line, excerpt, excluded=()):
    """Additional physical context affects search ranking, not quoted source text."""
    related = " ".join(c["text"] for c in line.get("context", ())
                       if c["ref"] not in excluded and c["ref"].rsplit(" · ячейка", 1)[0] not in excluded)
    return mask((related[:300] + " " + excerpt).strip())


def fragments(d):
    seen = set()
    for i, f in enumerate(d["facts"]):
        seen.add(f["ref"])
        if f["state"] == "confirmed":
            text = f["key"] + ": " + f["value"]
            clean = f["key"] if f["key"] in PRIVATE_FIELDS else mask(text)
            yield d, fact_reference(d, i, f), text, clean
    for line in d["lines"]:
        text = line["text"]
        if line["ref"] not in seen and "{{" not in text:
            for offset in range(0, len(text), 500):
                excerpt = text[offset : offset + 560]
                yield d, line["ref"], excerpt, contextual_text(line, excerpt, seen)


def semantic_enabled():
    """Files alone are not availability. Probe a fixed string once per edition.

    A broken/missing runtime or invalid model remains disabled until restart or
    replacement of the local files. The health probe never sees user content.
    """
    global _HEALTH
    signature = model_signature()
    if signature is None or _FAILED == signature:
        return False
    if _HEALTH[0] == signature:
        return _HEALTH[1]
    with HEALTH_LOCK:
        if _FAILED == signature:
            return False
        if _HEALTH[0] == signature:
            return _HEALTH[1]
        with LOCK:
            # A file update must not reuse an in-memory session or embeddings
            # from the previous local edition.
            model.cache_clear()
            CACHE.clear()
            try:
                import numpy as np

                vectors = encode(["query: проверка локального поиска"])
                valid = bool(vectors.shape == (1, E5_DIM) and np.isfinite(vectors).all())
            except Exception:
                valid = False
        valid = valid and model_signature() == signature
        _HEALTH = (signature, valid)
        return valid


@lru_cache(maxsize=1)
def model():
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    import onnxruntime as ort
    from tokenizers import Tokenizer

    ort.disable_telemetry_events()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    session = ort.InferenceSession(
        str(MODEL / "model_quantized.onnx"), opts, providers=["CPUExecutionProvider"]
    )
    tokenizer = Tokenizer.from_file(str(MODEL / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=192)
    tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
    return session, tokenizer


def encode(texts):
    """Normalize optional-runtime failures, including ONNX-specific errors."""
    global _FAILED
    try:
        import numpy as np

        session, tokenizer = model()
        parts = tokenizer.encode_batch(texts)
        ids = np.asarray([p.ids for p in parts], dtype=np.int64)
        attention = np.asarray([p.attention_mask for p in parts], dtype=np.int64)
        output = session.run(
            None,
            {
                "input_ids": ids,
                "attention_mask": attention,
                "token_type_ids": np.zeros_like(ids),
            },
        )[0]
        if output.shape != (*ids.shape, E5_DIM) or not np.isfinite(output).all():
            raise ValueError("Некорректное измерение E5")
        pooled = (output * attention[:, :, None]).sum(axis=1).astype(np.float32)
        norm = np.linalg.norm(pooled, axis=1, keepdims=True)
        if not np.isfinite(norm).all() or (norm <= 1e-8).any():
            raise ValueError("Некорректный вектор E5")
        return pooled / norm
    except Exception as exc:
        # onnxruntime's InvalidProtobuf and several tokenizer errors are not
        # RuntimeError subclasses. Keep details out of user answers.
        _FAILED = model_signature()
        raise SemanticUnavailable("Локальная модель E5 недоступна") from exc


def neural_scores(pid, query, passages):
    # Cache only vectors and opaque, project-scoped keys. Reusing unchanged
    # text is safe because the current review decisions supply the candidates.
    keys = [(pid, sha256(s.encode()).digest()) for s in passages]
    with LOCK:
        missing = {k: s for k, s in zip(keys, passages) if k not in CACHE}
        unique = list(missing)
        for start in range(0, len(unique), 16):
            batch = unique[start : start + 16]
            vectors = encode(["passage: " + missing[k] for k in batch])
            for k, v in zip(batch, vectors):
                CACHE[k] = v
        q = encode(["query: " + mask(query)])[0]
        scores = [float(q @ CACHE[k]) for k in keys]
        while len(CACHE) > 16000:
            CACHE.popitem(last=False)
        return scores


def slot_hints(slots):
    """Read-only suggestions. Only the public dictionary is cached, never form values."""
    from .extraction import KEYS

    if not semantic_enabled():
        return {}
    vocabulary = [(key, text) for key, names in KEYS.items() for text in [key, *names]]
    passages = [text for _, text in vocabulary]
    choices = {}
    hints = {}
    for slot in slots:
        label = slot["label"]
        if slot["key"] or label == "Поле без подписи" or len(label) < 4:
            continue
        if label not in choices:
            if len(choices) >= 24:
                continue
            try:
                scores = neural_scores("form-slots", label, passages)
            except (OSError, ValueError, RuntimeError):
                return hints
            ranks = {}
            for (key, _), score in zip(vocabulary, scores):
                ranks[key] = max(ranks.get(key, -1), score)
            first, second = sorted(ranks, key=ranks.get, reverse=True)[:2]
            # The runner-up must represent another field, not a synonym of the first.
            decisive = ranks[first] >= 0.90 and ranks[first] - ranks[second] >= 0.018
            choices[label] = first if decisive else ""
        if choices[label]:
            hints[slot["id"]] = choices[label]
    return hints


POSTINGS = OrderedDict()
INDEX_LOCK = Lock()


def indexed(pid, d, query, focus, short):
    # Each revision has its own index. Rejected versions never enter the current candidate set.
    key = (pid, d["id"], d["revision"])
    with INDEX_LOCK:
        if key not in POSTINGS:
            entries = []
            reverse = {}
            for _, loc, text, clean in fragments(d):
                tokens = terms(clean)
                for token in tokens:
                    reverse.setdefault(token, []).append(len(entries))
                entries.append(
                    (loc, text, clean, tokens, sum(n * n for n in tokens.values()))
                )
            POSTINGS[key] = (entries, reverse)
            while len(POSTINGS) > 32:
                POSTINGS.popitem(last=False)
        entries, reverse = POSTINGS[key]
        POSTINGS.move_to_end(key)
    hits = {i for term in query for i in reverse.get(term, ())}
    if short or focus or len(entries) <= 24:
        hits.update(range(len(entries)))
    elif semantic_enabled():
        hits.update(range(min(8, len(entries))))
    for i in sorted(hits):
        yield entries[i]


def retrieve(p, q):
    if not q.strip():
        return []
    query = terms(mask(q))
    aliases = {
        "подпис": "Подписант",
        "номер договор": "Договор",
        "дата": "Дата работ",
        "когда": "Дата работ",
        "контакт": "Контакты",
        "телефон": "Контакты",
        "реквизит": "Реквизиты",
        "получател": "Адресат",
    }
    focus = {v for k, v in aliases.items() if k in q.casefold()}
    candidates = []
    from .evidence import current_document

    for d in confirmed(p):
        if not current_document(p["id"], d):
            continue
        for loc, text, clean, tokens, size in indexed(
            p["id"], d, query, focus, len(q.strip()) < 3
        ):
            common = tokens.keys() & query.keys()
            lexical = sum(tokens[k] * query[k] for k in common) / math.sqrt(
                max(
                    1,
                    size * sum(n * n for n in query.values()),
                )
            )
            if len(q.strip()) < 3 and q.lower() in text.lower():
                lexical = 1
            candidates.append(
                (
                    lexical,
                    clean,
                    dict(
                        doc=d["id"],
                        name=d["name"],
                        version=d["version"],
                        ref=loc,
                        text=text,
                    ),
                )
            )
    # Bound CPU cost on very large schedules. Rerank the strongest lexical candidates.
    candidates.sort(key=lambda row: -row[0])
    candidates = candidates[:192]
    if not candidates:
        return []
    scores = [0] * len(candidates)
    if semantic_enabled():
        try:
            scores = neural_scores(p["id"], q, [row[1] for row in candidates])
        except (OSError, RuntimeError, ValueError):
            pass  # Optional E5 failure must not remove lexical candidates.
    result = []
    for (lexical, _, source), semantic in zip(candidates, scores):
        bonus = 0.45 if source["text"].partition(":")[0] in focus else 0
        if lexical >= 0.16 or semantic >= 0.845 or bonus:
            result.append((lexical + 4 * semantic + bonus, source))
    return [v for _, v in sorted(result, key=lambda x: -x[0])[:8]]
