"""Resolve the project's own participant from role and independent local header evidence."""
from . import source_scope, party_names


def candidate(project, role, *, explicit=False):
    if project.get("own") or project.get("sample"):
        return None
    matches = [b for b in project["blocks"] if b["type"] == "organization" and b["kind"] == role]
    if len(matches) != 1:
        return None
    chosen = matches[0]
    if explicit:
        return chosen["id"]
    identity = party_names.card_identity(chosen["name"])
    if not identity:
        return None
    # A selected/default role alone is not provenance. An explicitly uploaded
    # own-organization source with redundant full/short legal identity in its
    # header corroborates the unique participant. Do not use body addressees,
    # shared documents, old sample artifacts, or a different participant's file.
    root = project["blocks"][0]["id"]
    proof = set()
    for doc in project["docs"]:
        if (doc["scope"] != "organization" or not doc.get("scopeExplicit")
                or doc.get("status") not in {"review", "confirmed"}
                or doc.get("demoSource") or doc.get("shared")
                or set(doc["blocks"]) != {root} or source_scope.unresolved(project,doc)):
            continue
        for line in doc.get("lines", []):
            ref = line.get("ref", "")
            if not (ref.startswith("Рисунок Word 1 · ") or ref.startswith("Колонтитул")
                    or ref in {"Абзац 1", "Абзац 2", "Абзац 3"}):
                continue
            banner, _ = party_names.image_brand_pair_gate(line.get("text", ""))
            if banner:
                value = party_names.exact_identity(banner["short"])
                if value:
                    proof.add(value)
    return chosen["id"] if proof == {identity} else None
