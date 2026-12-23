from hashlib import sha256
from typing import Literal

from pydantic import Field

from .extraction import KEYS
from .projects import Key, Model, find, now, require, uid


class Decision(Model):
    key: str
    value: str = Field(max_length=500)
    state: Literal["confirmed", "rejected"]
    ref: str = Field(max_length=160)


class Review(Model):
    build_graph: bool = False
    blocks: list[Key] | None = Field(default=None, min_length=1, max_length=100)
    version: str
    status: Literal["confirmed", "rejected"]
    facts: list[Decision] = Field(max_length=300)


def attach(p, doc, ids):
    require(
        ids and set(ids) <= {b["id"] for b in p["blocks"]}, "Выберите существующий блок"
    )
    doc["blocks"] = list(dict.fromkeys(ids))


class Placement(Model):
    blocks: list[Key] = Field(min_length=1, max_length=100)


def add_document(p, name, data, content, blocks):
    docs = p["docs"]
    digest = sha256(data).hexdigest()
    for d in docs:
        if d["digest"] == digest:
            attach(p, d, d["blocks"] + blocks)
            return d, False
    require(
        len(docs) < 100
        and sum(d["size"] for d in docs) + len(data) <= 150 * 1024 * 1024,
        "Лимит тестового проекта — 100 файлов и 150 МБ",
    )
    version = 1 + sum(d["name"] == name for d in docs)
    doc = dict(
        id=uid(),
        name=name,
        size=len(data),
        digest=digest,
        version=version,
        added=now(),
        status="review",
        revision=uid(),
        **content,
    )
    attach(p, doc, blocks)
    docs.insert(0, doc)
    return doc, True


def review(p, key, decision, role):
    doc = find(p["docs"], key)
    require(
        doc["revision"] == decision.version,
        "Документ изменился. Откройте его заново.",
        409,
    )
    if decision.blocks is not None:
        attach(p, doc, decision.blocks)
    if decision.status == "confirmed":
        require(len(decision.facts) >= len(doc["facts"]), "Проверьте все поля")
        facts = []
        refs = {line["ref"] for line in doc["lines"]} | {"Вручную"}
        for i, f in enumerate(decision.facts):
            before = doc["facts"][i] if i < len(doc["facts"]) else None
            require(
                f.key in KEYS and (f.state == "rejected" or f.value.strip()),
                "Уточните значение или отклоните поле",
            )
            if before:
                require(f.ref == before["ref"], "Источник изменился")
            else:
                require(f.ref in refs, "Неизвестный источник")
            facts.append(
                dict(
                    **f.model_dump(),
                    raw=before["raw"] if before else "",
                    group=before["group"] if before else "",
                )
            )
        doc["facts"] = facts
    doc.update(status=decision.status, revision=uid(), checked=now(), reviewer=role)


def confirmed(p):
    # Only the newest confirmed revision per name supplies fields.
    names = set()
    for d in p["docs"]:
        if d["name"] in names or d["status"] != "confirmed":
            continue
        names.add(d["name"])
        yield d
