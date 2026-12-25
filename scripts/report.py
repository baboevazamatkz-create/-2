"""Build the optional test report from a new, synthetic session with no external data."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from hashlib import sha256
from html import escape
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def examples(folder):
    # Set the path before importing the API. A separate interpreter is required.
    if "server.storage" in sys.modules:
        raise RuntimeError("Запустите скрипт в отдельном процессе")
    os.environ.update(BIS_LAB="1", STROYSVOD_DB=str(folder.parent / "example.sqlite3"))
    from fastapi.testclient import TestClient

    from server.main import app

    manifest = {}
    with TestClient(app) as client:
        state = client.post("/api/session").raise_for_status().json()
        client.headers["Authorization"] = "Bearer " + state["token"]
        url = "/api/p/" + state["project"]["id"]
        project = state["project"]
        root, *blocks = project["blocks"]
        if root["name"] != "Хандыга · учебный объект" or len(project["docs"]) != 9:
            raise ValueError("Ожидались только девять учебных файлов")
        graph = dict(
            project=dict(name=root["name"], id=root["id"], city=root["kind"]),
            blocks=blocks,
            links=project["links"],
        )
        (folder / "project.json").write_text(
            json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (folder / "sources").mkdir()
        sources = {}
        for index, doc in enumerate(project["docs"], 1):
            filename = "sources/" + str(index) + ".docx"
            original = client.get(
                url + "/docs/" + doc["id"] + "/file"
            ).raise_for_status()
            (folder / filename).write_bytes(original.content)
            sources[doc["name"]] = filename
        for filename, prompt, expected in (
            (
                "letter.docx",
                "Подготовь письмо заказчику по объекту Хандыга о переносе сроков",
                (
                    "У-95",
                    "Примеров",
                    "согласовании переноса сроков\nПросим",
                    "⟦Новый срок⟧",
                ),
            ),
            (
                "aosr.docx",
                "Составь АОСР на армирование плиты по имеющимся документам",
                ("армирование плиты", "У-С-89", "КЖ-04", "⟦Дата работ⟧"),
            ),
        ):
            result = (
                client.post(url + "/command", json={"query": prompt})
                .raise_for_status()
                .json()
            )
            draft = result["project"]["drafts"][0]
            if draft["stage"] != "verified" or result["result"]["draft"] != draft["id"]:
                raise ValueError("Черновик недоступен")
            binary = (
                client.get(url + "/orders/" + draft["id"] + "/word")
                .raise_for_status()
                .content
            )
            if sha256(binary).hexdigest() != draft["artifact"]["sha256"]:
                raise ValueError("Хеш не совпал")
            (folder / filename).write_bytes(binary)
            plain = subprocess.check_output(
                [
                    "pandoc",
                    "-f",
                    "docx",
                    "-t",
                    "plain",
                    "--wrap=none",
                    str(folder / filename),
                ],
                text=True,
            )
            if not all(value.lower() in plain.lower() for value in expected):
                raise ValueError("Проверьте текст " + filename)
            manifest[filename] = dict(
                command=prompt,
                sha256=sha256(binary).hexdigest(),
                missing=draft["missing"],
                evidence={
                    k: {
                        "value": v["value"],
                        "document": v["name"],
                        "file": sources[v["name"]],
                        "location": v["ref"],
                        "version": v["version"],
                    }
                    for k, v in draft["fields"].items()
                    if v
                },
            )
    (folder / "evidence.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    return manifest, sources


def sources_page(manifest, sources):
    page = [
        "<h1>Откуда взяты данные</h1><p>Откройте учебный оригинал по ссылке в таблице. Здесь перечислены сведения, подобранные для задачи. Некоторые из них нужны для проверки и не печатаются на выбранном бланке.</p>"
    ]
    for name, step in manifest.items():
        page.append("<h2>" + escape(step["command"]) + "</h2>")
        page.append(
            "<p>Нужно проверить или дополнить — "
            + escape(", ".join(step["missing"]))
            + ".</p>"
        )
        page.append(
            "<table><thead><tr><th>Поле</th><th>Значение</th><th>Оригинал</th></tr></thead><tbody>"
        )
        for field, row in step["evidence"].items():
            page.append(
                "<tr><td>"
                + escape(field)
                + "</td><td>"
                + escape(row["value"])
                + '</td><td><a href="'
                + row["file"]
                + '" download="'
                + escape(row["document"])
                + '">'
                + escape(row["document"])
                + "</a><br>"
                + escape(row["location"])
                + "</td></tr>"
            )
        page.append(
            "</tbody></table><small>SHA-256 · "
            + escape(name)
            + " · "
            + step["sha256"]
            + "</small>"
        )
    page.append("<h2>Все учебные источники</h2><ul>")
    for title, path in sources.items():
        page.append(
            '<li><a href="'
            + path
            + '" download="'
            + escape(title)
            + '">'
            + escape(title)
            + "</a></li>"
        )
    page.append(
        '</ul><p><a href="project.json" download>Схема Хандыги в JSON</a> · <a href="evidence.json">Сведения по полям в JSON</a></p>'
    )
    return "".join(page)


def main():
    if not (ROOT / "dist/index.html").is_file():
        raise SystemExit("Сначала выполните npm run build")
    with tempfile.TemporaryDirectory() as work:
        dest = Path(work) / "inspection"
        dest.mkdir()
        manifest, sources = examples(dest)
        shutil.copytree(ROOT / "docs/evaluation", dest / "evaluation")
        for name in ("BIS_REPORT.md", "BRAIN_ROADMAP.md", "runbook.md"):
            shutil.copyfile(ROOT / "docs" / name, dest / name)
        shutil.copyfile(ROOT / "dist-web/index.html", dest / "BIS-Web.html")
        content = subprocess.check_output(
            [
                "pandoc",
                "-f",
                "gfm",
                "-t",
                "html5",
                "--wrap=none",
                str(dest / "BIS_REPORT.md"),
            ],
            text=True,
        )
        template = (ROOT / "scripts/report.html").read_text(encoding="utf-8")
        page = template.replace("<!--report-->", content)
        details = template.replace(
            "<!--report-->", sources_page(manifest, sources)
        ).replace('href="sources.html">Источники полей', 'href="index.html">К отчёту')
        (dest / "index.html").write_text(page, encoding="utf-8")
        (dest / "sources.html").write_text(details, encoding="utf-8")
        with ZipFile(dest / "bis-test.zip", "w", compression=ZIP_DEFLATED) as output:
            for item in sorted(dest.rglob("*")):
                if item.is_file() and item.name != "bis-test.zip":
                    if item.name in ("index.html", "sources.html"):
                        offline = item.read_text(encoding="utf-8").replace(
                            'href="bis-test.zip" download>Скачать комплект ZIP',
                            'href="BIS-Web.html">Открыть BIS Web',
                        )
                        output.writestr(item.name, offline)
                    else:
                        output.write(item, arcname=str(item.relative_to(dest)))
        shutil.copytree(dest, ROOT / "dist/inspection", dirs_exist_ok=True)
        print("Учебные письмо и АОСР прочитаны Pandoc, отчёт доступен в /inspection/")


if __name__ == "__main__":
    main()
