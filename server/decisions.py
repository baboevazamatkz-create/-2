"""Explicit, version-bound decisions. No name matching, global defaults or inferred consent."""

from typing import Literal

from .evidence import Evidence
from .projects import Model, find, now, require


class Preference(Model):
    version: int
    target: Literal["template", "authority"]
    enabled: bool


def scope(kind, site, company):
    # IDs only contain word characters and dashes. The containing project
    # is already authorized and owns its own preference namespace.
    return "/".join([kind, site, company]) if site and company else ""


def mandate(row):
    return row.doc["revision"] + ":" + row.group


def context(p, kind, site, company):
    return p.get("preferences", {}).get(scope(kind, site, company), {})


def learn(p, draft, action):
    require(
        draft["type"] not in ("custom", "correspondence"),
        "Решение нельзя переносить между разными формами.",
    )
    key = scope(draft["type"], draft["activeBlock"], draft["activeCompany"])
    require(key, "Сначала определите объект и организацию.")
    prefs = p.setdefault("preferences", {})
    require(len(prefs) < 200 or key in prefs, "Достигнут лимит решений проекта.")
    choices = prefs.setdefault(key, {})
    if action.enabled:
        if action.target == "template":
            chosen = draft["activeTemplate"]
            require(chosen and chosen != "builtin", "Выберите подтверждённый бланк")
            doc = find(p["docs"], chosen)
        else:
            chosen = draft["activeAuthority"]
            signer = draft["fields"].get("Подписант")
            require(chosen and signer, "Сначала укажите действующее основание подписи")
            doc = find(p["docs"], signer["doc"])
        choices[action.target] = dict(
            value=chosen, doc=doc["id"], revision=doc["revision"], time=now()
        )
    else:
        choices.pop(action.target, None)
        if not choices:
            prefs.pop(key, None)


def apply(p, order):
    if not p.get("preferences"):
        return
    graph = Evidence(p, order["query"], order["block"], order["organization"])
    if graph.blocked:
        return
    prefs = context(p, order["type"], graph.site, graph.company)
    accepted = []
    for key, decision in prefs.items():
        if order.get(key):
            continue
        eligible = any(
            d["id"] == decision["doc"] and d["revision"] == decision["revision"]
            for d in graph.docs
        )
        if not eligible:
            # Fail closed. A future explicit selection can clear the sentinel.
            order[key] = "!expired"
            continue
        order[key] = decision["value"]
        accepted.append("бланк" if key == "template" else "основание подписи")
    if accepted:
        order["events"].append(
            dict(
                time=now(),
                action="Подтверждённый выбор",
                detail="Для этого объекта и организации применены ранее проверенные данные · "
                + ", ".join(accepted),
            )
        )
