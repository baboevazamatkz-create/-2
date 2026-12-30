"""A private, reproducible handover of one verified draft and its actual sources."""

import io
import json
from hashlib import sha256
from html import escape
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from . import mapped_participants, mapped_plan, artifacts, correspondence, draft_privacy, matching, shared_library, table_sample, order_sample
from .documents import KINDS, confirmed
from .evidence import Evidence
from .projects import require


def delivery_index(p, draft):
    """Select by verified field references. The UI never supplies document IDs."""
    sources = {}
    approved = {doc["id"]: doc for doc in confirmed(p)}

    layout_only = {}
    if draft["type"] == "correspondence":
        graph = Evidence(p, draft["query"], draft["activeBlock"], draft["activeCompany"])
        layout_only = {d["id"]: d for d in correspondence.recognized_layouts(graph, draft["activeTemplate"]) + correspondence.derived_layouts(graph, draft["activeTemplate"])}
    elif draft["type"] in {"aosr", "offer"} and draft.get("layoutOnly"):
        graph = Evidence(p, draft["query"], draft["activeBlock"], draft["activeCompany"])
        layout_only = {d["id"]: d for d in correspondence.typed_blank_layouts(graph, draft["type"])}
    elif draft["type"] == "custom" and draft.get("layoutOnly"):
        graph = Evidence(p, draft["query"], draft["activeBlock"], draft["activeCompany"])
        layout_only = {d["id"]: d for d in matching.pending_layouts(graph) + table_sample.derived_layouts(graph,draft["activeTemplate"]) + order_sample.derived_layouts(graph,draft["activeTemplate"])}

    def add(key, purpose):
        layout = purpose == "Бланк" and key == draft["activeTemplate"] and key in layout_only
        require(key in approved or layout, "Источник отозван. Обновите черновик.", 409)
        doc = layout_only[key] if layout else approved[key]
        if key not in sources:
            sources[key] = dict(
                id=key,
                name=doc["name"],
                kind=KINDS[doc["kind"]],
                version=doc["version"],
                revision=doc["revision"],
                checked=doc.get("checked"),
                **({"layoutOnly": True} if layout else {}),
                **({"derivedLayout": True, "originalIncluded": False} if layout and (doc.get("derivedLayout") or doc.get("derivedTable") or doc.get("derivedOrder")) else {}),
                reasons=[],
                sha256=doc["digest"],
                **(
                    {
                        k: doc[k]
                        for k in (
                            "shared",
                            "libraryRevision",
                            "sourceProject",
                            "sourceDoc",
                            "sourceRevision",
                        )
                    }
                    if doc.get("shared")
                    else {}
                ),
            )
        if purpose not in sources[key]["reasons"]:
            sources[key]["reasons"].append(purpose)

    if draft["activeTemplate"] != "builtin":
        add(draft["activeTemplate"], "Бланк")
    for key, field in draft["fields"].items():
        if field and field["doc"] != "request":
            add(field["doc"], key)
            if draft["type"]=="correspondence" and key in {"Адресат","Подписант"}:
                # A letter source ledger needs the exact references, not
                # all unrelated terms/personnel in the contract/card.
                sources[field["doc"]]["originalIncluded"]=False
    if draft["type"] == "correspondence" and draft.get("autoDraft"):
        for quote in draft["autoDraft"]["sources"]:
            key = quote["doc"]
            already = key in sources
            add(key, "Выдержка для сверки · черновик письма")
            if not already:
                # The user asked for a draft, not automatic packaging of
                # every consulted original. Include only the exact citation.
                sources[key]["originalIncluded"] = False
            sources[key].setdefault("quotedExcerpts", []).append({
                "ref": quote["location"], "text": quote["text"], "sha256": quote["text_digest"],
            })
    for field in draft.get("linkEvidence", []):
        # Recipient/signatory may be explicitly supplied by the requester.
        # This evidence is retained in the manifest but is not a source
        # document or a revocable library grant (same rule as fields above).
        if field["doc"] == "request":
            continue
        add(
            field["doc"],
            (
                "Основание реквизитов письма · " if draft["type"]=="correspondence" else
                "Подтверждённое основание · " if draft.get("profilePurpose")
                else "Связь с журналом · "
            )
            + field["key"],
        )
        if draft["type"]=="correspondence":
            sources[field["doc"]]["originalIncluded"]=False
    for field in draft.get("requirements", []):
        add(field["doc"], "Регламент")
    # A number in an amendment is not the evidence for the primary agreement.
    if any(f and f["kind"] == "amendment" for f in draft["fields"].values()):
        graph = Evidence(
            p, draft["query"], draft["activeBlock"], draft["activeCompany"]
        )
        for row in graph.contracts:
            add(row.doc["id"], "Основной договор")
    return sources


def html_report(info):
    def esc(s):
        return escape(str(s))

    table = []
    for key, field in info["fields"].items():
        if not field:
            suggestion = info.get("mappedProvisionalSuggestions", {}).get(key)
            party = info.get("mappedParticipants", {}).get("slots", {}).get(key)
            if party:
                table.append(f"<tr><td>{esc(key)}</td><td class='gap'>{esc(mapped_participants.display_value(party))} (в предварительном Word)</td>"
                             f"<td>{esc(party['formalRole'])} по договору · {esc(party['name'])} · {esc(party['ref'])}</td></tr>")
                continue
            if key=="Адресат" and info.get("letterAddressee",{}).get("provisional"):
                suggestion=info["letterAddressee"]["provisional"]
                table.append(f"<tr><td>{esc(key)}</td><td class='gap'>НЕ ПРОВЕРЕНО · {esc(suggestion['value'])} ({esc(suggestion['formalRole'])} по договору)</td>"
                             f"<td>{esc(suggestion['name'])} · {esc(suggestion['ref'])} · редакция {esc(suggestion['revision'])}</td></tr>")
                continue
            if key=="Подписант" and info.get("letterExecutive",{}).get("provisional"):
                suggestion=info["letterExecutive"]["provisional"]
            if suggestion:
                location = "в ячейке Word" if suggestion.get("inCell") else "только в реестре"
                table.append(f"<tr><td>{esc(key)}</td><td class='gap'>НЕ ПРОВЕРЕНО · {esc(suggestion['value'])} ({location})</td>"
                             f"<td>{esc(suggestion['name'])} · {esc(suggestion['ref'])} · редакция {esc(suggestion['revision'])}</td></tr>")
                continue
            table.append(
                f"<tr><td>{esc(key)}</td><td colspan='2' class='gap'>Требуется подтверждение</td></tr>"
            )
            continue
        if field["doc"] == "request":
            table.append(
                f"<tr><td>{esc(key)}</td><td>{esc(field['value'])}</td><td>Поручение</td></tr>"
            )
            continue
        doc = info["sources"][field["doc"]]
        name=(esc(doc["name"]) if doc.get("originalIncluded") is False else
              f'<a href="{doc["file"]}">{esc(doc["name"])}</a>')
        table.append(
            f'<tr><td>{esc(key)}</td><td>{esc(field["value"])}</td><td>{name} · версия {doc["version"]} · {esc(field["ref"])}</td></tr>'
        )
    requisites=info.get("letterAddressee",{}).get("requisites")
    if requisites:
        for key,field in requisites["proof"]["fields"].items():
            location="в Word и в реестре" if key==requisites.get("wordAddress") else "только в реестре"
            column="левая колонка" if field["side"]=="left" else "правая колонка"
            table.append(f"<tr><td>{esc(key)} адресата</td><td class='gap'>НЕ ПРОВЕРЕНО · {esc(field['value'])} ({esc(location)})</td>"
                         f"<td>{esc(requisites['name'])} · {esc(requisites['ref'])} · {esc(column)}</td></tr>")
    parties = info.get("mappedParticipants") or {}
    party_rows = "".join(
        f"<tr><td>{esc(v['formalRole'])} по договору</td><td class='gap'>{esc(mapped_participants.display_value(v))} "
        f"({'в поле Word' if any(s['formalRole']==v['formalRole'] for s in parties.get('slots',{}).values()) else 'в отдельном приложении Word'})</td>"
        f"<td>{esc(v['name'])} · {esc(v['ref'])} · редакция {esc(v['revision'])}</td></tr>"
        for v in parties.get("context",[])
    )
    if party_rows:
        own = parties["own"]
        party_rows += (f"<tr><td>Основание собственной организации</td><td class='gap'>НЕ ПРОВЕРЕНО · {esc(own['short'])}</td>"
                       f"<td>{esc(own['name'])} · {esc(own['ref'])} · редакция {esc(own['revision'])}</td></tr>")
    plan = info.get("mappedPlan") or {}
    planned = "".join(
        f"<tr><td>{esc(v['key'])}</td><td class='gap'>{esc(mapped_plan.display_value(v))}</td>"
        f"<td>{esc(v['name'])} · {esc(v['ref'])}</td></tr>"
        for v in plan.get("context", [])
    )
    docs = [
        (f'<li>{esc(s["name"])} · оригинал не включён в комплект</li>' if s.get("originalIncluded") is False else f'<li><a href="{s["file"]}">{esc(s["name"])}</a> · {esc(s["kind"])} · {esc(", ".join(s["reasons"]))}</li>')
        for s in info["sources"].values()
    ]
    checks = [
        *info["conflicts"],
        *info["warnings"],
        *["Сверить с регламентом · " + r["value"] for r in info["requirements"]],
    ]
    checks.extend("Требует проверки · " + n for n in info["pending"])
    notes = "".join(f"<li>{esc(x)}</li>" for x in checks)
    return (
        """<!doctype html><html lang="ru"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
    <title>Проверка ПТО</title><style>
    body{max-width:960px;margin:auto;padding:18px;color:#143153;font:16px/1.6 system-ui;overflow-wrap:anywhere}
    table{width:100%;table-layout:fixed;border-collapse:collapse}th,td{padding:8px;border-bottom:1px solid #dae4f2;text-align:left}
    a{color:#155ac2}th{background:#eef5fc}.gap,li{color:#855000}h1{font-size:1.6em}
    @media(max-width:500px){td,th{padding:4px;font-size:13px}ul{padding-left:18px}}
    </style><body>"""
        + f"<b>ПТО · {esc(info['project'])}</b><h1>{esc(info['title'])}</h1>"
        + '<p><a href="draft.docx">Открыть черновик Word</a> · <a href="manifest.json">Основания и контрольные суммы</a></p>'
        + "<p>Внутренний комплект для инженерной проверки. Полные исходные документы могут содержать дополнительные сведения. Перед передачей проверьте состав и доступ получателя.</p>"
        + f"<p>Полей без подтверждения — {len(info['missing'])}. Подписание и утверждение не выполнялись.</p>"
        + (f"<h2>Проверить</h2><ul>{notes}</ul>" if notes else "")
        + "<h2>Сведения и источники</h2><table><thead><tr><th>Поле</th><th>Значение</th><th>Основание</th></tr></thead><tbody>"
        + "".join(table)
        + "</tbody></table>"
        + (f"<h2>Предварительные стороны договора (не подтверждение участия в работах)</h2><table><tbody>{party_rows}</tbody></table>" if party_rows else "")
        + (f"<h2>Проектная подготовка (не подтверждение выполнения)</h2><table><tbody>{planned}</tbody></table>" if planned else "")
        + "<h2>Приложения</h2><ul>"
        + "".join(docs)
        + "</ul></body></html>"
    ).encode()


def assemble_zip(con, p, draft):
    word = artifacts.read(con, p, draft)
    sources = delivery_index(p, draft)
    manifest = dict(
        schema=1,
        project=p["blocks"][0]["name"],
        task=draft["id"],
        title=draft["title"],
        status="engineering_review",
        draftSha256=sha256(word).hexdigest(),
        basis=draft["basis"],
        sharedDependencies=draft.get("sharedDependencies", []),
        fields=draft["fields"],
        formFieldMap=draft.get("formFieldMap", []),
        missing=draft["missing"],
        provisionalSuggestions=draft.get("provisionalSuggestions", {}) if draft.get("partial") else {},
        mappedParticipants=draft.get("mappedParticipants",{}),
        mappedPlan=draft.get('mappedPlan', {}),
        mappedProvisionalSuggestions=draft.get("mappedProvisionalSuggestions", {}),
        letterAddressee=draft.get("letterAddressee",{}),
        letterExecutive=draft.get("letterExecutive",{}),
        letterFormSelection=draft.get("letterFormSelection",{}),
        linkEvidence=draft.get("linkEvidence", []),
        profilePurpose=draft.get("profilePurpose"),
        requirements=draft.get("requirements", []),
        pending=[d["name"] for d in draft["pending"]],
        warnings=draft["warnings"],
        conflicts=draft["conflicts"],
        sources=sources,
    )
    buf = io.BytesIO()
    with ZipFile(buf, "w") as output:

        def write(path, data):
            entry = ZipInfo(path)  # Stable timestamp and safe generated paths.
            output.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=3)

        write("draft.docx", word)
        for n, (key, source) in enumerate(sources.items(), 1):
            doc = next(d for d in p["docs"] if d["id"] == key)
            raw = shared_library.source_bytes(con, p, doc)
            require(
                sha256(raw).hexdigest() == source["sha256"],
                "Не удалось подтвердить целостность оригинала. Архив не выдан.",
                409,
            )
            if source.get("originalIncluded") is False:
                continue
            if key==draft["activeTemplate"] and doc["name"].lower().endswith(".docx"):
                _, sensitive=draft_privacy.redact(raw)
                if sensitive:
                    source["originalIncluded"]=False
                    source["redactedTemplateOriginal"]=True
                    continue
            ext = source["name"].rsplit(".", 1)[-1].lower()
            if ext not in (
                "docx",
                "xlsx",
                "pdf",
                "txt",
                "csv",
                "png",
                "jpg",
                "jpeg",
                "doc",
            ):
                ext = "bin"
            source["file"] = f"sources/{n:03d}.{ext}"
            write(source["file"], raw)
        write("index.html", html_report(manifest))
        write(
            "manifest.json",
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode(),
        )
    with ZipFile(buf) as archive:
        require(
            archive.testzip() is None
            and len(archive.namelist()) == 3 + sum(s.get("originalIncluded") is not False for s in sources.values())
            and sha256(archive.read("draft.docx")).hexdigest()
            == manifest["draftSha256"]
            and all(
                sha256(archive.read(s["file"])).hexdigest() == s["sha256"]
                for s in sources.values() if s.get("originalIncluded") is not False
            ),
            "Комплект не прошёл проверку",
            409,
        )
    return buf.getvalue()
