"""Operations on an isolated project graph. Import never grants permissions."""

import secrets
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ROLES = [
    "Генподрядчик",
    "Заказчик",
    "Субподрядчик",
    "Поставщик",
    "Проектировщик",
    "Технадзор",
]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Key = Annotated[str, StringConstraints(pattern=r"^[\w-]{1,64}$")]
Coord = Annotated[float, Field(ge=-100000, le=100000)]
MAX_BLOCKS = 100


def uid():
    return secrets.token_hex(12)


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def require(condition, message, status=400):
    if not condition:
        raise HTTPException(status, message)


def find(rows, key):
    for row in rows:
        if row["id"] == key:
            return row
    raise HTTPException(404, "Запись не найдена")


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Point(Model):
    id: Key
    x: Coord
    y: Coord


class Block(Point):
    type: Literal[
        "project",
        "knowledge",
        "organization",
        "object",
        "section",
        "part",
        "pto",
        "supply",
    ]
    name: Name
    kind: str = Field(default="", max_length=80)
    pinned: bool = False


class ImportedBlock(Block):
    x: Coord = 0
    y: Coord = 0


class Link(Model):
    source: Key = Field(alias="from")
    to: Key
    relation: str = Field(default="связь", max_length=60)
    sourcePort: Literal["l-1", "l0", "l1", "r-1", "r0", "r1", "t0", "b0"] | None = None
    targetPort: Literal["l-1", "l0", "l1", "r-1", "r0", "r1", "t0", "b0"] | None = None


class Project(Model):
    id: Key = "root"
    name: Name
    city: str = Field(default="", max_length=80)


class Import(Model):
    project: Project
    blocks: list[ImportedBlock] = Field(default_factory=list, max_length=MAX_BLOCKS - 1)
    links: list[Link] = Field(default_factory=list, max_length=300)


def check_links(blocks, links):
    ids = {b["id"] for b in blocks}
    by_id = {b["id"]: b for b in blocks}
    seen = set()
    for link in links:
        pair = frozenset((link["from"], link["to"]))
        require(
            len(pair) == 2 and pair <= ids,
            "Связь указывает на отсутствующий блок или на себя",
        )
        for endpoint, field in (("from", "sourcePort"), ("to", "targetPort")):
            port = link.get(field)
            require(port is None or port in ("l0", "r0", "t0", "b0") or by_id[link[endpoint]]["type"] == "project", "Точка подключения недоступна")
        require(pair not in seen, "Такая связь уже есть")
        seen.add(pair)


def slot(blocks, left):
    root = blocks[0]
    x = root["x"] + (-360 if left else 390)
    y = root["y"] + 54
    for i in range(1, MAX_BLOCKS * 2):
        if all(abs(b["x"] - x) >= 270 or abs(b["y"] - y) >= 150 for b in blocks):
            break
        y = root["y"] + 54 + 174 * ((i + 1) // 2) * (1 if i % 2 == 0 else -1)
    return x, y


def new_project(data: Import):
    p = data.project
    blocks = [
        Block(id=p.id, type="project", name=p.name, kind=p.city, x=0, y=0).model_dump()
    ]
    for block in data.blocks:
        require(block.type != "project", "Оставьте только один основной блок проекта")
        blocks.append(block.model_dump())
    require(
        len({b["id"] for b in blocks}) == len(blocks),
        "Идентификаторы блоков повторяются",
    )
    links = [link.model_dump(by_alias=True, exclude_none=True) for link in data.links]
    check_links(blocks, links)
    # The project identifier is the root. Connect each orphaned component once.
    connected = {p.id}
    for block in blocks:
        if block["id"] not in connected:
            links.append({"from": p.id, "to": block["id"], "relation": "проект"})
            connected.add(block["id"])
        while True:
            old = len(connected)
            for link in links:
                if {link["from"], link["to"]} & connected:
                    connected.update((link["from"], link["to"]))
            if old == len(connected):
                break
    require(len(links) <= 300, "Слишком много связей")
    # Preserve explicitly positioned cards. Lay out missing positions and
    # resolve intersections with the automatically created root.
    for i, b in enumerate(blocks[1:], 1):
        if "x" not in data.blocks[i - 1].model_fields_set or any(
            a["x"] < b["x"] + 242
            and a["x"] + (272 if idx == 0 else 242) > b["x"]
            and a["y"] < b["y"] + 126
            and a["y"] + (234 if idx == 0 else 126) > b["y"]
            for idx, a in enumerate(blocks[:i])
        ):
            b["x"], b["y"] = slot(blocks[:i], i % 2 == 1)
    return dict(id=uid(), blocks=blocks, links=links, docs=[], drafts=[], version=0)


def save_block(p, b: Block):
    from . import source_scope
    source_scope.ensure_all(p)
    old = next((item for item in p["blocks"] if item["id"] == b.id), None)
    if old:
        require(b.type == old["type"], "Нельзя менять тип блока")
        if old['name']!=b.name or old['kind']!=b.kind:
            p.get('blockRegister',{}).pop(b.id,None)
        if old["kind"] != b.kind and old["type"] == "organization":
            require(
                all(d.get("organization") != b.id for d in p["drafts"]),
                "Смените организацию в поручении до изменения роли",
            )
        old.update(b.model_dump(exclude={"x", "y"}))
    else:
        require(
            len(p["blocks"]) < MAX_BLOCKS
            and len(p["links"]) < 300
            and b.type != "project",
            "Создайте отдельный проект",
        )
        p["blocks"].append(b.model_dump())
        p["links"].append(
            {"from": p["blocks"][0]["id"], "to": b.id, "relation": "проект"}
        )

    source_scope.ensure_all(p)
    source_scope.restore_drafts(p)

def remove_block(p, key):
    from . import source_scope
    require(key != p.get("own"), "Нельзя удалить свою организацию")
    card=find(p["blocks"],key)
    require(card["type"] != "project", "Нельзя удалить проект с холста")
    source_scope.ensure_all(p)
    source_scope.detached_draft(p,card)
    p["links"] = [l for l in p["links"] if key not in (l["from"], l["to"])]
    p["blocks"] = [b for b in p["blocks"] if b["id"] != key]
    p.get('blockRegister',{}).pop(key,None)
    source_scope.ensure_all(p)


def suggest(p, name, text):
    """Retain internal evidence scope, but never file sources into department archives."""
    import re

    s = (name + " " + text[:6000]).lower()
    ids = []
    for b in p["blocks"][1:]:
        if b['type'] in ('pto','supply'):
            continue
        label = b["name"].lower()
        clues = {
            "knowledge": "шаблон|бланк|регламент|приказ|форма ",
        }
        needle = clues.get(b["type"])
        if (
            (len(label) > 3 and label in s)
            or (needle and re.search(needle, s))
            or (b["type"] == "organization" and b["kind"] and b["kind"].lower() in s)
        ):
            ids.append(b["id"])
    return list(dict.fromkeys([p["blocks"][0]["id"], *ids]))


def from_document(p, doc):
    """Build the graph only from reviewed parties and sites. No permission changes."""
    import re

    def normalize(name):
        return " ".join(re.findall(r"[\w-]+", name.casefold()))

    parties = {
        "Технический заказчик",
        "Заказчик",
        "Генподрядчик",
        "Поставщик",
        "Проектировщик",
        "Застройщик",
        "Подрядчик",
        "Субподрядчик",
    }
    new = []
    sites=[]
    for f in doc["facts"]:
        if f["state"] != "confirmed" or f["key"] not in parties | {"Объект"}:
            continue
        name = f["value"].strip()
        if not normalize(name) or len(name) > 100:
            continue
        typ = "object" if f["key"] == "Объект" else "organization"
        matches = [
            b
            for b in p["blocks"]
            if b["type"] == typ
            and (typ == "object" or b["kind"] == f["key"])
            and normalize(name) == normalize(b["name"])
        ]
        if len(matches) > 1:
            continue
        match = matches[0] if matches else None
        if match is None:
            if len(p["blocks"]) >= MAX_BLOCKS or len(p["links"]) >= 300:
                break
            x, y = slot(p["blocks"], typ == "organization")
            match = Block(
                id=uid(),
                type=typ,
                kind=f["key"] if typ == "organization" else "",
                name=name,
                x=x,
                y=y,
            )
            save_block(p, match)
            match = p["blocks"][-1]
            new.append(match["id"])
        if typ=="object":
            sites.append(match)
    # A unique reviewed object name is semantic evidence belonging to the
    # source, not a visual filing relation. Never replace another object's
    # existing explicit context or bind participant cards automatically.
    if doc.get("scope")=="project" and len({b["id"] for b in sites})==1:
        from . import source_scope
        source_scope.ensure(p,doc)
        if not any(t["type"] in source_scope.SITES for t in doc["sourceContext"]["targets"]):
            doc["sourceContext"]["targets"].append(source_scope.descriptor(sites[0],p["blocks"]))
            source_scope.refresh(p,doc)
    return new
