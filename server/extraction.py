"""Local-only text extraction. The web process launches this module in a bounded worker."""

import io
import json
import os
import re
import subprocess
import sys
import zipfile
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .projects import require

DATA = Path(__file__).resolve().parents[1] / ".data" / "tessdata"
EXTENSIONS = {"pdf", "docx", "xlsx", "png", "jpg", "jpeg", "txt", "csv"}
MAX_BYTES = 12 * 1024 * 1024
KEYS = {
    "Заказчик": ["организация заказчика"],
    "Застройщик": [],
    "Генподрядчик": ["генеральный подрядчик", "наша организация", "отправитель"],
    "Подрядчик": ["исполнитель"],
    "Проектировщик": ["генпроектировщик"],
    "Поставщик": [],
    "Объект": ["объект строительства", "наименование объекта"],
    "Договор": [
        "номер договора",
        "договор подряда",
        "договор генподряда",
        "договор №",
        "№ договора",
    ],
    "Адресат": ["кому", "получатель", "представитель заказчика", "фио адресата"],
    "Контакты": [
        "адрес для уведомлений",
        "email",
        "e-mail",
        "контакт",
        "почта",
        "адрес заказчика",
    ],
    "Реквизиты": ["реквизиты заказчика", "бин", "инн"],
    "Подписант": ["директор", "руководитель", "представитель подрядчика"],
    "Основание": ["причина", "причина приостановки"],
    "Период": ["срок", "период приостановки"],
    "Опора": ["номер опоры", "опора №", "№ опоры"],
    "Работы": ["вид работ", "виды работ", "наименование работ"],
    "Дата работ": ["дата", "дата монтажа", "дата выполнения работ", "даты работ"],
    "Чертёж": ["чертеж", "шифр", "схема", "проектная документация"],
}
ALIASES = {
    alias.lower(): key for key, aliases in KEYS.items() for alias in [key, *aliases]
}


def quantity(value):
    try:
        v = Decimal(
            str(value).strip().replace(" ", "").replace("\xa0", "").replace(",", ".")
        )
        if v.is_finite() and 0 < v <= 10**12 and v.as_tuple().exponent >= -8:
            return format(v.normalize(), "f")
    except InvalidOperation:
        pass
    return None


def cell(value):
    if isinstance(value, datetime):
        return value.strftime("%d.%m.%Y")
    return "" if value is None else str(value).strip()


class Reader:
    def __init__(self):
        self.lines = []
        self.facts = []
        self.items = []
        self.chars = 0
        self.ocr = False
        self.uncertain = []
        self.warnings = set()

    def line(self, ref, raw, extract_pairs=True):
        for n, l in enumerate(raw.splitlines(), 1):
            text = " ".join(l.split())
            if not text:
                continue
            self.chars += len(text)
            if self.chars > 150000 or len(self.lines) > 3500:
                raise ValueError("Слишком много текста. Разделите файл на части.")
            loc = f"{ref} · {n}" if "\n" in raw else ref
            self.lines.append(dict(ref=loc, text=text))
            if not extract_pairs or "{{" in text or len(text) > 600:
                continue
            m = re.fullmatch(r"(.{1,45}?)\s*[:=|]\s*(.+)", text)
            if m and text.count("|") < 2:
                self.fact(m[1], m[2], loc)
            else:
                m = re.search(
                    r"(?i)\b(договор|опора)(?:\s+подряда)?\s*№\s*([\w./-]+)", text
                )
                if m and text.count("|") < 2:
                    self.fact(m[1], m[2], loc)

    def fact(self, key, value, ref, group=""):
        key = ALIASES.get(key.lower().strip(" .:"))
        if key and value and len(self.facts) >= 250:
            self.warnings.add(
                "Извлечены первые 250 полей. Разделите документ, чтобы проверить остальные."
            )
        if key and value and len(value) <= 500 and len(self.facts) < 250:
            self.facts.append(
                dict(
                    key=key,
                    value=value,
                    raw=value,
                    ref=ref,
                    state="pending",
                    group=group,
                )
            )

    def table(self, rows, prefix):
        header = {}
        columns = {}
        for n, row in enumerate(rows, 1):
            if n > 5000:
                raise ValueError("Разделите таблицу на части до 5000 строк.")
            values = [cell(v) for v in row]
            ref = f"{prefix} · строка {n}"
            labels = [v.lower().strip(" .:") for v in values]
            keys = {i: k for i, k in enumerate(labels) if k in ALIASES}
            self.line(
                ref,
                " | ".join(values).strip(" |"),
                extract_pairs=not (columns or header or len(keys) >= 2),
            )
            if len(keys) >= 2 and any(
                k in ("дата", "дата работ", "дата монтажа", "опора", "номер опоры")
                for k in keys.values()
            ):
                columns = keys
                continue
            found = {}
            for i, label in enumerate(labels):
                if re.match(
                    "^(наименование|материал|позиция|работа|название|ресурс|товар|описание)",
                    label,
                ):
                    found["name"] = i
                elif re.fullmatch(
                    r"ед(иница)?\.?\s*(изм(ерения)?)?|единицы измерения", label
                ):
                    found["unit"] = i
                elif re.match(r"^(кол-?во|количество|объ[её]м|расход)", label):
                    found["qty"] = i
            if len(found) == 3:
                header = found
                columns = {}
                continue
            if columns:
                for i, k in columns.items():
                    if i < len(values):
                        self.fact(k, values[i], ref, ref)
            if header and len(values) > max(header.values()):
                entry = {k: values[i] for k, i in header.items()}
                qty = quantity(entry["qty"])
                if entry["name"] and entry["unit"] and qty:
                    self.items.append(
                        dict(name=entry["name"], unit=entry["unit"], qty=qty, ref=ref)
                    )
                elif entry["name"] and not entry["name"].lower().startswith("итого"):
                    self.warnings.add(
                        "Есть строки без корректной единицы или количества. Они пропущены."
                    )
        if len(self.items) > 1000:
            raise ValueError("Разделите ведомость на части до 1000 позиций.")

    def image(self, image, ref):
        self.ocr = True
        if image.width * image.height > 22_000_000:
            raise ValueError("Слишком большое изображение")
        image.thumbnail((2700, 2700))
        out = io.BytesIO()
        image.convert("RGB").save(out, format="PNG")
        cmd = [
            "tesseract",
            "stdin",
            "stdout",
            "--tessdata-dir",
            str(DATA),
            "-l",
            "rus",
            "--psm",
            "6",
            "-c",
            "tessedit_create_tsv=1",
        ]
        if not (DATA / "rus.traineddata").is_file():
            raise ValueError("Не установлен русский язык OCR")
        proc = subprocess.run(
            cmd,
            input=out.getvalue(),
            capture_output=True,
            timeout=18,
            check=True,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
        # TSV confidence describes recognition, not factual correctness.
        groups = {}
        for row in proc.stdout.decode().splitlines()[1:]:
            parts = row.split("\t", 11)
            if len(parts) != 12 or parts[0] != "5" or not parts[11].strip():
                continue
            groups.setdefault(tuple(parts[1:5]), []).append(
                (parts[11], float(parts[10]))
            )
        for n, words in enumerate(groups.values(), 1):
            loc = f"{ref} · {n}"
            self.line(loc, " ".join(word for word, _ in words))
            if min(conf for _, conf in words) < 75:
                self.uncertain.append(loc)

    def read(self, ext, data):
        stream = io.BytesIO(data)
        if ext in ("docx", "xlsx"):
            with zipfile.ZipFile(stream) as z:
                if (
                    len(z.infolist()) > 1500
                    or sum(e.file_size for e in z.infolist()) > 60_000_000
                ):
                    raise ValueError("Слишком большой распакованный документ")
                if any("vbaproject" in n.lower() for n in z.namelist()):
                    raise ValueError("Файлы с макросами не поддерживаются")
        if ext == "docx":
            from docx import Document

            doc = Document(stream)
            for i, para in enumerate(doc.paragraphs, 1):
                self.line(f"Абзац {i}", para.text)
            for i, table in enumerate(doc.tables, 1):
                self.table(
                    ([c.text for c in row.cells] for row in table.rows), f"Таблица {i}"
                )
            if not self.lines:
                from PIL import Image

                for rel in doc.part.rels.values():
                    if not rel.is_external and rel.reltype.endswith("/image"):
                        self.image(
                            Image.open(io.BytesIO(rel.target_part.blob)), "Скан в Word"
                        )
        elif ext == "xlsx":
            from openpyxl import load_workbook

            wb = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
            for sheet in wb:
                if sheet.sheet_state == "visible":
                    self.table(
                        sheet.iter_rows(
                            values_only=True, max_col=min(120, sheet.max_column or 120)
                        ),
                        sheet.title,
                    )
                    if (sheet.max_column or 0) > 120:
                        self.warnings.add("Прочитаны первые 120 столбцов.")
            wb.close()
        elif ext == "pdf":
            import pdfplumber
            import pypdfium2 as pdf

            with pdf.PdfDocument(data) as doc, pdfplumber.open(stream) as tabular:
                if len(doc) > 100:
                    raise ValueError("До 100 страниц в одном PDF")
                for i in range(len(doc)):
                    page = doc[i]
                    text = page.get_textpage().get_text_bounded()
                    ref = f"Стр. {i + 1}"
                    if text.strip():
                        self.line(ref, text)
                        if re.search(
                            r"(?i)наименование|объ[её]м|количество|единиц|кол-во|дата работ",
                            text,
                        ):
                            for n, table in enumerate(
                                tabular.pages[i].extract_tables(), 1
                            ):
                                self.table(table, f"{ref} · таблица {n}")
                    else:
                        self.image(
                            page.render(
                                scale=min(2.6, 2600 / max(page.get_size()))
                            ).to_pil(),
                            ref,
                        )
                    page.close()
        elif ext in ("jpg", "jpeg", "png"):
            from PIL import Image, ImageOps

            image = Image.open(stream)
            if image.width * image.height > 22_000_000:
                raise ValueError("Слишком большое изображение")
            self.image(ImageOps.exif_transpose(image), "Скан")
        else:
            try:
                value = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                value = data.decode("cp1251")
            if "\x00" in value:
                raise ValueError("Некорректный текстовый файл")
            if ext == "csv":
                import csv

                delimiter = max([";", ",", "\t"], key=value.splitlines()[0].count)
                self.table(csv.reader(io.StringIO(value), delimiter=delimiter), "CSV")
            else:
                self.line("Текст", value)
        if not self.lines:
            self.warnings.add(
                "Текст не найден. Проверьте оригинал или добавьте поля вручную."
            )
        return dict(
            lines=self.lines,
            facts=self.facts,
            items=self.items,
            ocr=self.ocr,
            uncertain=self.uncertain,
            warnings=sorted(self.warnings),
        )


def extract(name, data):
    ext = name.rsplit(".", 1)[-1].lower()
    require(
        ext in EXTENSIONS and "." in name,
        "Нужен PDF, DOCX, XLSX, CSV, TXT, PNG или JPEG",
    )
    require(0 < len(data) <= MAX_BYTES, "Файл должен быть непустым и не больше 12 МБ")
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "server.extraction", ext],
            input=data,
            capture_output=True,
            check=False,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        require(False, "Обработка заняла больше минуты. Разделите файл.")
    require(
        proc.returncode == 0,
        "Не удалось прочитать файл. Проверьте формат, размер и защиту паролем.",
    )
    result = json.loads(proc.stdout)
    require("error" not in result, result.get("error"))
    return result


def render_scan(data, ext, page):
    require(
        ext in ("png", "jpg", "jpeg", "pdf") and 1 <= page <= 100,
        "Нет изображения страницы",
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "server.extraction", ext, str(page)],
            input=data,
            timeout=18,
            capture_output=True,
            check=False,
        )
    except subprocess.TimeoutExpired:
        require(False, "Превышено время обработки страницы")
    require(
        proc.returncode == 0 and proc.stdout.startswith(b"\x89PNG"),
        "Не удалось показать страницу",
    )
    return proc.stdout


def raster(data, ext, page):
    if ext == "pdf":
        import pypdfium2 as pdf

        with pdf.PdfDocument(data) as doc:
            target = doc[page - 1]
            scale = min(2.8, 2200 / max(target.get_size()))
            image = target.render(scale=scale).to_pil().copy()
    else:
        from PIL import Image, ImageOps

        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    image.thumbnail((2200, 2200))
    image.convert("RGB").save(sys.stdout.buffer, format="PNG")


if __name__ == "__main__":
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (1_500_000_000, 1_500_000_000))
    resource.setrlimit(resource.RLIMIT_CPU, (45, 48))
    if len(sys.argv) == 3:
        raster(sys.stdin.buffer.read(), sys.argv[1], int(sys.argv[2]))
        sys.exit(0)
    try:
        print(
            json.dumps(
                Reader().read(sys.argv[1], sys.stdin.buffer.read()), ensure_ascii=False
            )
        )
    except (ValueError, IndexError) as e:
        message = (
            str(e)
            if type(e) is ValueError and str(e) and str(e)[0].isupper()
            else "Файл повреждён или имеет неверный формат."
        )
        print(json.dumps(dict(error=message[:160])))
