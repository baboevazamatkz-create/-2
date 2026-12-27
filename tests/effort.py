"""Fixed synthetic PTO handover and the cost of repeated short questions."""

import io
import json
import os
import statistics
import tempfile
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient


def run():
    with tempfile.TemporaryDirectory() as work:
        os.environ["STROYSVOD_DB"] = str(Path(work) / "lab.sqlite3")
        os.environ["BIS_LAB"] = "1"
        from server import artifacts, orchestrator, providers
        from server.main import app

        c = TestClient(app, client=("127.0.0.1", 50000))
        user = c.post("/api/session").raise_for_status().json()
        c.headers["Authorization"] = "Bearer " + user["token"]
        base = "/api/p/" + user["project"]["id"]
        stats = dict(
            inputs=len(user["project"]["docs"]),
            review="preapproved synthetic documents",
        )

        def ask(text):
            return (
                c.post(base + "/command", json={"query": text})
                .raise_for_status()
                .json()
            )

        with (
            patch.object(providers, "ask") as llm,
            patch.object(providers, "remote") as external,
            patch.object(artifacts, "render", wraps=artifacts.render) as render,
        ):
            steps = [
                ("Завершили армирование плиты на участке Секция 1.", "aosr"),
                ("Сделай из того, что есть. Остальное допишу", "partial"),
                ("Кто должен подписать этот акт?", "signers"),
                ("Проверь комплектность", "checklist"),
                ("Пришли комплект ПТО", "package"),
                ("Пришли файл", "download"),
            ]
            outputs = [ask(q) for q, _ in steps]
            drafts = [o["project"]["drafts"][0] for o in outputs]
            d = drafts[-1]
            assert d["artifact"] and d["fields"]["Сертификат"]["value"] == "У-С-89"
            stats.update(
                commands=len(steps),
                route_errors=sum(
                    o["result"]["intent"] != target
                    for o, (_, target) in zip(outputs, steps)
                ),
                unexpected_clarifications=sum(
                    o["result"]["kind"] == "clarify" for o in outputs
                ),
                required_partial_consents=sum(
                    o["result"]["intent"] == "partial" for o in outputs
                ),
                tasks=len({x["id"] for x in drafts}),
                docx_builds=render.call_count,
                manual_field_posts=0,
                manual_template_choices=0,
                populated=sum(bool(v) for v in d["fields"].values()),
                unconfirmed=len(d["missing"]),
                provider_calls=llm.call_count + external.call_count,
            )
            addr = base + "/orders/" + d["id"]
            docx = c.get(addr + "/word").raise_for_status().content
            first = c.get(addr + "/package").raise_for_status().content
            second = c.get(addr + "/package").raise_for_status().content
            with ZipFile(io.BytesIO(first)) as zipfile:
                manifest = json.loads(zipfile.read("manifest.json"))
                stats.update(
                    zip_originals=len(manifest["sources"]),
                    repeat_zip=first == second,
                    verified=docx == zipfile.read("draft.docx")
                    and sha256(docx).hexdigest() == d["artifact"]["sha256"],
                )
            assert all(
                (
                    stats["verified"],
                    stats["repeat_zip"],
                    stats["docx_builds"] == 1,
                    stats["tasks"] == 1,
                    not stats["route_errors"],
                )
            )
            for n in range(9):
                c.post(
                    base + "/orders",
                    json=dict(
                        type="aosr", query="Подготовь АОСР на пробную работу " + str(n)
                    ),
                ).raise_for_status()
            assert len(ask("Какой аванс?")["project"]["drafts"]) == 10
            with patch.object(
                orchestrator, "assemble", wraps=orchestrator.assemble
            ) as assembly:
                ms = []
                for _ in range(10):
                    start = perf_counter()
                    reply = ask("Какой аванс?")
                    ms.append(round(1000 * (perf_counter() - start), 1))
                    assert "15 %" in reply["result"]["answer"]
                stats["short_questions"] = dict(
                    count=10,
                    existing_drafts=10,
                    assembly_calls=assembly.call_count,
                    ms=ms,
                    median_ms=round(statistics.median(ms), 1),
                )
        print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run()
