"""Independent synthetic Word/PDF/XLSX cross-base acceptance, no real data."""

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import pypdfium2 as pdfium
from docx import Document
from docx.shared import Pt
from openpyxl import Workbook
from test_shared_library import project, session, upload

OFFICE = shutil.which("soffice") or shutil.which("libreoffice")


def document(*lines):
    d = Document()
    d.styles["Normal"].font.name = "Arial" if sys.platform == "win32" else "DejaVu Sans"
    d.styles["Normal"].font.size = Pt(12)
    for line in lines:
        d.add_paragraph(line)
    return d


def word(d):
    stream = BytesIO()
    d.save(stream)
    return stream.getvalue()


def two_page_pdf(first, second):
    d = document(*first)
    d.add_page_break()
    for line in second:
        d.add_paragraph(line)
    with tempfile.TemporaryDirectory(prefix="bis-mixed-formats-") as folder:
        path = Path(folder)
        src = path / "regulation.docx"
        src.write_bytes(word(d))
        env = {
            k: v
            for k, v in os.environ.items()
            if k in {"PATH", "LANG", "LC_ALL", "LD_LIBRARY_PATH", "FONTCONFIG_FILE", "SystemRoot", "SYSTEMROOT", "WINDIR"}
        }
        env.update(
            HOME=folder, TMPDIR=folder, TMP=folder, TEMP=folder, XDG_CACHE_HOME=folder
        )
        subprocess.run(
            [
                OFFICE,
                "-env:UserInstallation=" + (path / "profile").as_uri(),
                "--headless",
                "--norestore",
                "--nodefault",
                "--nolockcheck",
                "--convert-to",
                "pdf:writer_pdf_Export",
                "--outdir",
                folder,
                str(src),
            ],
            check=True,
            env=env,
            timeout=45,
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        data = (path / "regulation.pdf").read_bytes()
    with pdfium.PdfDocument(data) as pdf:
        pages = [pdf[i].get_textpage().get_text_bounded() for i in range(len(pdf))]
    return data, pages


def journal(rows):
    wb = Workbook()
    ws = wb.active
    ws.title = "Журнал проверки"
    ws.append(["Дата работ", "Работы", "Материал", "Партия", "Участок"])
    for row in rows:
        ws.append(row)
    stream = BytesIO()
    wb.save(stream)
    wb.close()
    return stream.getvalue()


@unittest.skipUnless(OFFICE, "Для проверки двухстраничного PDF требуется LibreOffice")
class MixedFormats(unittest.TestCase):
    def test_actual_pdf_docx_xlsx_three_bases_word_and_manifest(self):
        for name in (
            "server.providers.remote",
            "server.providers.ask",
            "socket.getaddrinfo",
        ):
            stub = self.enterContext(patch(name, side_effect=AssertionError(name)))
            self.addCleanup(stub.assert_not_called)
        c = session()
        nonce = secrets.token_hex(3)
        target = project(c, "Стенд Нефрит " + nonce)
        work = "Испытание клапана В-16" + nonce
        neighbor = "Испытание клапана В-160" + nonce
        cert, other_cert = "ПС-" + nonce, "ЧУЖОЙ-" + nonce
        qty, other_qty = str(18 + secrets.randbelow(19)), "999"
        rule, other_rule = (
            "стабилизация " + qty + " минут",
            "стабилизация " + other_qty + " минут",
        )
        pdf, pages = two_page_pdf(
            ["Работы: " + neighbor, "Требуется: " + other_rule],
            ["Работы: " + work, "Требуется: " + rule],
        )
        self.assertEqual(len(pages), 2)
        self.assertIn(other_rule, pages[0])
        self.assertIn(rule, pages[1])
        self.assertTrue(pdf.startswith(b"%PDF-"))
        normative = upload(
            c, target, "Регламент.pdf", pdf, "knowledge", "rules", "standard"
        )
        journal_bytes = journal(
            [
                ("09.05.2025", neighbor, "Эластомер", "А-17", "Цех"),
                ("12.05.2025", work, "Эластомер", "А-71", "Цех"),
            ]
        )
        self.assertTrue(journal_bytes.startswith(b"PK"))
        log = upload(
            c, target, "Журнал.xlsx", journal_bytes, "project", "site", "journal"
        )
        cert_bytes = word(
            document("Сертификат: " + cert, "Партия: А-71", "Материал: Эластомер")
        )
        proof = upload(
            c,
            target,
            "Паспорт.docx",
            cert_bytes,
            "organization",
            "company",
            "certificate",
        )
        upload(
            c,
            target,
            "Соседний паспорт.docx",
            word(
                document(
                    "Сертификат: " + other_cert, "Партия: А-17", "Материал: Эластомер"
                )
            ),
            "organization",
            "company",
            "certificate",
        )
        form = document()
        form.add_heading("Лист проверки арматуры", 1)
        fields = ["Работы", "Дата работ", "Сертификат", "Требуется", "Протокол"]
        table = form.add_table(rows=0, cols=2)
        for key in fields:
            row = table.add_row().cells
            row[0].text = key
            row[1].text = "{{" + key + "}}"
        form_bytes = word(form)
        template = upload(
            c, target, "Лист.docx", form_bytes, "knowledge", "rules", "custom_form"
        )

        response = (
            c.post(
                target + "/command",
                json={
                    "query": "Какой сертификат и что требуется для " + work + "?",
                    "automatic": True,
                },
            )
            .raise_for_status()
            .json()["result"]
        )
        self.assertIn(cert, response["answer"], response)
        self.assertIn(rule, response["answer"], response)
        self.assertNotIn(other_cert, str(response))
        self.assertNotIn(other_rule, str(response))
        neighbor_response = (
            c.post(
                target + "/command",
                json={
                    "query": "Какой сертификат и что требуется для " + neighbor + "?",
                    "automatic": True,
                },
            )
            .raise_for_status()
            .json()["result"]
        )
        self.assertIn(other_cert, neighbor_response["answer"], neighbor_response)
        self.assertIn(other_rule, neighbor_response["answer"], neighbor_response)
        self.assertNotIn(cert, neighbor_response["answer"])
        self.assertNotIn(rule, neighbor_response["answer"])
        self.assertTrue(
            all(
                f["ref"].startswith("Стр. 1")
                for f in neighbor_response["sources"]
                if f["doc"] == normative["id"]
            )
        )
        self.assertEqual(
            {f["doc"] for f in response["sources"]},
            {normative["id"], proof["id"], log["id"]},
        )
        self.assertTrue(
            all(
                f["ref"].startswith("Стр. 2")
                for f in response["sources"]
                if f["doc"] == normative["id"]
            )
        )
        result = (
            c.post(
                target + "/command",
                json={
                    "query": "Создай лист проверки арматуры для "
                    + work
                    + " с пропусками",
                    "automatic": True,
                },
            )
            .raise_for_status()
            .json()
        )
        draft = next(
            d
            for d in result["project"]["drafts"]
            if d["id"] == result["result"]["draft"]
        )
        self.assertEqual(
            draft["stage"],
            "verified",
            (draft["warnings"], draft["conflicts"], draft.get("failure")),
        )
        self.assertEqual(draft["activeTemplate"], template["id"])
        self.assertEqual(set(draft["missing"]), {"Протокол"})
        for key, source, prefix in (
            ("Дата работ", log, "Журнал проверки"),
            ("Сертификат", proof, "Абзац"),
            ("Требуется", normative, "Стр. 2"),
        ):
            field = draft["fields"][key]
            self.assertEqual(
                (field["doc"], field["revision"]), (source["id"], source["revision"])
            )
            self.assertTrue(field["ref"].startswith(prefix), (key, field))
        url = target + "/orders/" + draft["id"]
        raw = c.get(url + "/word").raise_for_status().content
        self.assertEqual(sha256(raw).hexdigest(), draft["artifact"]["sha256"])
        cells = [row.cells[1].text for row in Document(BytesIO(raw)).tables[0].rows]
        self.assertEqual(cells, [work, "12.05.2025", cert, rule, "⟦Протокол⟧"])
        with ZipFile(
            BytesIO(c.get(url + "/package").raise_for_status().content)
        ) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(archive.read("draft.docx"), raw)
            self.assertEqual(
                set(manifest["sources"]),
                {d["id"] for d in (normative, proof, log, template)},
            )
            for doc, original in (
                (normative, pdf),
                (proof, cert_bytes),
                (log, journal_bytes),
                (template, form_bytes),
            ):
                row = manifest["sources"][doc["id"]]
                self.assertEqual(row["sha256"], sha256(original).hexdigest())
                self.assertEqual(archive.read(row["file"]), original)

    def test_old_pdf_requires_new_review_and_expiry_stays_global(self):
        c = session()
        p = project(c, "Учебный пересмотр")
        first, second = "Наладка насоса Н-17", "Наладка насоса Н-18"
        raw, _ = two_page_pdf(
            ["Работы: " + first, "Требуется: контроль 17 минут"],
            ["Работы: " + second, "Требуется: контроль 28 минут"],
        )
        with patch("server.documents.group_pdf_work", return_value=None):
            legacy = upload(
                c, p, "Старый регламент.pdf", raw, "knowledge", "rules", "standard"
            )
        self.assertTrue(all(not f["group"] for f in legacy["facts"]))
        duplicate = (
            c.post(
                p + "/upload",
                params={"scope": "knowledge", "block": "rules"},
                files={"file": ("Старый регламент.pdf", raw)},
            )
            .raise_for_status()
            .json()
        )
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(duplicate["uploaded"], legacy["id"])
        url = p + "/docs/" + legacy["id"]
        same = c.get(url).raise_for_status().json()
        self.assertEqual(same["revision"], legacy["revision"])
        c.post(
            url + "/review",
            json={
                "status": "confirmed",
                "version": same["revision"],
                "facts": [
                    {
                        "key": f["key"],
                        "ref": f["ref"],
                        "value": f["value"],
                        "state": "confirmed",
                    }
                    for f in same["facts"]
                ],
            },
        ).raise_for_status()
        current = c.get(url).raise_for_status().json()
        self.assertNotEqual(current["revision"], legacy["revision"])
        self.assertEqual(
            {f["group"] for f in current["facts"]}, {"pdf-page:1", "pdf-page:2"}
        )
        from server.evidence import records

        self.assertEqual(
            {r.one("Работы"): r.one("Требуется") for r in records(current)},
            {first: "контроль 17 минут", second: "контроль 28 минут"},
        )
        raw, _ = two_page_pdf(
            [
                "Действует до: 01.01.2020",
                "Работы: " + first,
                "Требуется: просроченный 17",
            ],
            ["Работы: " + second, "Требуется: просроченный 28"],
        )
        expired = upload(
            c, p, "Просроченный регламент.pdf", raw, "knowledge", "rules", "standard"
        )
        from server.evidence import current_document

        self.assertFalse(current_document(p.split("/")[-1], expired))
        self.assertTrue(all(not r.valid() for r in records(expired)))

    def test_design_exact_sheet_and_ambiguous_same_page_rejected(self):
        c = session()
        p = project(c, "Учебные чертежи")
        # Fixed mixed letter/digit suffix reproduces a legitimate mark that
        # also fits the visual page detector. A random nonce can miss it.
        nonce = "785f61"
        valid, ambiguous, competing = (
            "Регулировка задвижки З-" + num + nonce for num in ("8", "80", "81")
        )
        raw, pages = two_page_pdf(
            [
                "Работы: " + ambiguous,
                "Работы: " + competing,
                "Чертёж: КЖ-ЧУЖОЙ",
                "Лист: 91",
            ],
            ["Работы: " + valid, "Чертёж: КЖ-" + nonce, "Лист: 7"],
        )
        self.assertIn("КЖ-ЧУЖОЙ", pages[0])
        self.assertIn("КЖ-" + nonce, pages[1])
        design = upload(
            c, p, "Рабочая документация.pdf", raw, "project", "site", "design"
        )
        log = upload(
            c,
            p,
            "Журнал.xlsx",
            journal(
                [
                    ("11.05.2025", ambiguous, "Сталь", "А-17", "Цех"),
                    ("12.05.2025", valid, "Сталь", "А-71", "Цех"),
                ]
            ),
            "project",
            "site",
            "journal",
        )
        # Both positive reference lookup and ambiguous linked record must
        # stay in the exact matcher, never launch visual OCR of the PDF.
        worker = self.enterContext(patch("server.pdf_tables.inspect", side_effect=AssertionError("reference lookup must not read visual table")))
        note_worker = self.enterContext(patch("server.pdf_notes.inspect", side_effect=AssertionError("reference lookup must not read visual note")))
        response = (
            c.post(
                p + "/command",
                json={
                    "query": "Какой чертёж и лист для " + valid + "?",
                    "automatic": True,
                },
            )
            .raise_for_status()
            .json()["result"]
        )
        self.assertIn("КЖ-" + nonce, response["answer"], response)
        self.assertIn("Лист — 7", response["answer"], response)
        self.assertNotIn("КЖ-ЧУЖОЙ", str(response))
        self.assertEqual(
            {f["doc"] for f in response["sources"]}, {design["id"], log["id"]}
        )
        self.assertTrue(
            all(
                f["ref"].startswith("Стр. 2")
                for f in response["sources"]
                if f["doc"] == design["id"]
            )
        )
        negative = (
            c.post(
                p + "/command",
                json={
                    "query": "Какой чертёж и лист для " + ambiguous + "?",
                    "automatic": True,
                },
            )
            .raise_for_status()
            .json()["result"]
        )
        self.assertNotIn("КЖ-ЧУЖОЙ", str(negative), negative)
        self.assertNotIn("КЖ-" + nonce, str(negative), negative)
        self.assertFalse(negative["sources"], negative)
        self.assertIn("нет подтверждения", negative["answer"])
        worker.assert_not_called()
        note_worker.assert_not_called()
        self.assertTrue(
            all(
                f["group"].startswith("pdf-unbound:")
                for f in design["facts"]
                if f["ref"].startswith("Стр. 1")
            )
        )
