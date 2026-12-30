"""Local-only text extraction. The web process launches this module in a bounded worker."""

import io
import ctypes
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .projects import require

DATA = Path(__file__).resolve().parents[1] / ".data" / "tessdata"
EXTENSIONS = {"pdf", "doc", "docx", "xlsx", "png", "jpg", "jpeg", "txt", "csv"}
MAX_FILE_MIB = 50
MAX_BYTES = MAX_FILE_MIB * 1024 * 1024
MAX_FILE_MESSAGE = f"Один файл — не больше {MAX_FILE_MIB} МБ"
KEYS = {
    "Субподрядчик": ["организация субподрядчика", "исполнитель субподряда"],
    "Сумма": [
        "стоимость",
        "сумма работ",
        "сумма договора",
        "цена договора",
        "стоимость работ",
        "итого",
        "всего",
        "бюджет",
        "общая стоимость",
        "сумма кп",
    ],
    "Объём": ["объем", "объем работ", "объём работ", "количество"],
    "Фундамент": ["номер фундамента", "марка фундамента"],
    "Единица": ["ед. изм", "единица измерения"],
    "Цена за единицу": ["расценка", "цена за ед", "цена за единицу работ"],
    "Текст предложения": ["содержание предложения", "текст кп", "предмет предложения"],
    "Дополнительные работы": ["дополнительная работа", "допработы"],
    "Дата": ["дата документа"],
    "Технический заказчик": ["техзаказчик"],
    "Аванс": ["авансовый платеж", "авансовый платёж", "размер аванса", "предоплата"],
    "Приказ": ["приказ о назначении", "номер приказа", "доверенность"],
    "Должность": ["должность подписанта"],
    "ФИО": ["фио представителя", "ф.и.о.", "фио подписанта"],
    "Полномочия": ["право подписи", "область полномочий"],
    "Действует с": ["начало действия"],
    "Действует до": ["срок полномочий", "окончание действия"],
    "Статус": ["статус документа"],
    "Материал": ["материалы", "марка материала"],
    "Партия": ["номер партии", "партия материала"],
    "Сертификат": ["паспорт качества", "сертификат качества", "документ качества"],
    "Исполнительная схема": ["исполнительная съёмка"],
    "Протокол": ["протокол испытаний"],
    "Требуется": ["требования к комплекту", "приложения", "испытания"],
    "Оси": ["в осях", "оси конструкции"],
    "Отметка": ["отметки"],
    "Участок": ["зона работ"],
    "Конструкция": ["элемент"],
    "Лист": ["номер листа"],
    "Редакция": ["изм.", "ревизия"],
    "Текст письма": ["содержание письма", "тема письма", "текст обращения"],
    "Новый срок": ["предлагаемый срок", "срок переноса"],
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
    "Реквизиты": [
        "банковские реквизиты заказчика",
        "реквизиты заказчика",
        "реквизиты подрядчика",
        "реквизиты генподрядчика",
        "реквизиты субподрядчика",
        "реквизиты технического заказчика",
        "реквизиты застройщика",
        "реквизиты проектировщика",
        "реквизиты поставщика",
        "бин",
        "инн",
    ],
    "Подписант": ["директор", "генеральный директор", "руководитель", "представитель подрядчика"],
    "Основание": ["причина", "причина приостановки"],
    "Период": [
        "срок",
        "период приостановки",
        "срок выполнения",
        "срок выполнения работ",
    ],
    "Опора": ["номер опоры", "опора №", "№ опоры"],
    "Работы": [
        "наименование работ и затрат",
        "работа",
        "вид работ",
        "виды работ",
        "наименование работ",
    ],
    "Дата работ": ["дата монтажа", "дата выполнения работ", "даты работ"],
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


PDF_MAX_PAGES = 300
PDF_BATCH_PAGES = 8
PDF_NATIVE_BATCH_PAGES = 40
PDF_GLOBAL_SECONDS = 1200
# A fresh bounded worker can recover an OCR call that inherited the previous
# batch's depleted budget. Retry only already visited incomplete pages; never
# extend the existing global deadline or re-read the full document.
PDF_RETRY_MAX_PAGES = 6
PDF_RETRY_SECONDS = 90
PDF_RETRY_WORKER_SECONDS = 45
PDF_INCOMPLETE_MARKERS = (
    "не выполнено OCR", "OCR не завершено", "не распознан",
    "графика не прочитана", "OCR ограничено", "низкая уверенность OCR",
)
PDF_PAGE_KEYS = ("lines", "facts", "items", "uncertain")
# Aggregate bounds are distinct from the smaller isolated-worker budgets.
PDF_TOTAL_TEXT_CHARS = 1_200_000
PDF_TOTAL_TEXT_LINES = 20_000
MAX_TEXT_CHARS = 150000
MAX_TEXT_LINES = 3501


class TextBudgetExceeded(ValueError):
    pass


def pdf_native_needs_raster(text_page):
    """Invisible/transparent/white-only PDF text is not direct visual evidence.

    A text layer can be legitimate OCR or arbitrary invisible content. For any
    suspicious paint mode use only rendered pixels for the entire page. This
    does not prove visibility of arbitrary overlays or clipping paths.
    """
    import pypdfium2 as pdf
    raw = pdf.raw
    seen = set()
    for i in range(text_page.count_chars()):
        obj = raw.FPDFText_GetTextObject(text_page.raw, i)
        if not obj:
            continue
        key = ctypes.cast(obj, ctypes.c_void_p).value
        if key in seen:
            continue
        seen.add(key)
        mode = raw.FPDFTextObj_GetTextRenderMode(obj)
        if mode in (3, 7):
            return True
        methods = []
        if mode in (0, 2, 4, 6):
            methods.append(raw.FPDFPageObj_GetFillColor)
        if mode in (1, 2, 5, 6):
            methods.append(raw.FPDFPageObj_GetStrokeColor)
        paints = []
        for method in methods:
            rgba = [ctypes.c_uint() for _ in range(4)]
            if method(obj, *(ctypes.byref(x) for x in rgba)):
                r,g,b,a = [x.value for x in rgba]
                paints.append(a == 0 or (r,g,b) == (255,255,255))
            else:
                paints.append(False)
        if paints and all(paints):
            return True
    return False


def xlsx_visibility(z, path):
    """Read only sheet display/formula metadata, not another worksheet copy."""
    from lxml.etree import iterparse
    from openpyxl.utils.cell import coordinate_from_string, column_index_from_string

    hidden_rows, hidden_cols, formulas = set(), set(), set()
    default_hidden = False
    explicit_visible_rows = set()
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with z.open(path.lstrip("/")) as source:
        parser = iterparse(source, events=("end",), resolve_entities=False, load_dtd=False, no_network=True)
        for _, node in parser:
            if node.tag == ns + "sheetFormatPr":
                default_hidden = node.get("zeroHeight") in ("1", "true")
            elif node.tag == ns + "row":
                r = int(node.get("r", 0))
                if 1 <= r <= 5001:
                    if node.get("hidden") in ("1", "true") or node.get("ht") in ("0", "0.0"):
                        hidden_rows.add(r)
                    elif node.get("hidden") in ("0", "false"):
                        explicit_visible_rows.add(r)
                node.clear()
            elif node.tag == ns + "col":
                if node.get("hidden") in ("1", "true") or node.get("width") in ("0", "0.0"):
                    hidden_cols.update(range(max(1, int(node.get("min",1))), min(120, int(node.get("max",120)))+1))
                node.clear()
            elif node.tag == ns + "c":
                if node.find(ns + "f") is not None and node.get("r"):
                    col, row = coordinate_from_string(node.get("r"))
                    col = column_index_from_string(col)
                    if row <= 5001 and col <= 120:
                        formulas.add((row,col))
                node.clear()
        if parser.root.getroottree().docinfo.doctype:
            raise ValueError("Недопустимая разметка Excel")
    return hidden_rows, hidden_cols, formulas, default_hidden, explicit_visible_rows


class Reader:
    def __init__(self):
        self.lines = []
        self.layout = []
        self.slots = []
        self.facts = []
        self.items = []
        self.chars = 0
        self.ocr = False
        self.uncertain = []
        self.warnings = set()
        self.ocr_calls = 0
        self.ocr_budget_hit = False
        self.pdf_coverage = None
        self.native_estimate = None
        # Bound the total OCR budget as well as each external call.
        self.ocr_deadline = time.monotonic() + 32

    def line(self, ref, raw, extract_pairs=True):
        for n, l in enumerate(raw.splitlines(), 1):
            text = " ".join(l.split())
            if not text:
                continue
            self.chars += len(text)
            if self.chars > MAX_TEXT_CHARS or len(self.lines) >= MAX_TEXT_LINES:
                raise TextBudgetExceeded("Слишком много текста. Разделите файл на части.")
            loc = f"{ref} · {n}" if "\n" in raw else ref
            self.lines.append(dict(ref=loc, text=text))
            if (
                not extract_pairs
                or any(tag in text for tag in ("{{", "[[", "___"))
                or len(text) > 600
            ):
                continue
            from .quantities import prose

            for key, value in prose(text).items():
                self.fact(key, value, loc, loc)
            m = re.fullmatch(r"(.{1,45}?)\s*[:=|]\s*(.+)", text)
            if m and text.count("|") < 2:
                self.fact(m[1], m[2], loc)
            else:
                m = re.search(
                    r"(?i)\b(договор|опора|приказ|сертификат)(?:\s+подряда|(?<=сертификат)\s+(?:качества|соответствия))?\s*№\s*([\w./-]+)",
                    text,
                )
                if m and text.count("|") < 2:
                    self.fact(m[1], m[2], loc)

    def fact(self, key, value, ref, group=""):
        key = ALIASES.get(key.lower().strip(" .:"))
        if group and key == "Дата":
            key = "Дата работ"
        if any(marker in value for marker in ("{{", "[[", "___")):
            return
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

    def table(self, rows, prefix, strict_pairs=False, estimate_scan=None):
        currency = {}
        header = {}
        columns = {}
        pair_group = ""
        ambiguous_context = []
        for n, row in enumerate(rows, 1):
            if n > 5000:
                raise ValueError("Разделите таблицу на части до 5000 строк.")
            # A cell may contain explicit line breaks (Excel wrap text or quoted
            # CSV). Preserve one searchable physical row with the same locator
            # as every typed field, the review form and the specification.
            values = [" ".join(cell(v).split()) for v in row]
            ref = f"{prefix} · строка {n}"
            if estimate_scan is not None and estimate_scan.handled_row == n:
                # Keep each visible physical estimate row one source link.
                # Specialized records retain the exact original cell strings;
                # never interpret numeric cost subheaders as quantities/facts.
                self.line(ref, " | ".join(" ".join(v.split()) for v in values).strip(" |"),
                          extract_pairs=False)
                columns, header, currency, pair_group = {}, {}, {}, ""
                ambiguous_context = []
                continue
            labels = [v.lower().strip(" .:") for v in values]
            keys = {i: k for i, k in enumerate(labels) if k in ALIASES}
            money = {
                i: re.fullmatch(
                    r"(?:сумма|стоимость(?: всего| работ)?|всего|итого)[ ,(]+(тг|тенге|руб|₽|₸|kzt|rub)[.)]*",
                    k,
                )
                for i, k in enumerate(labels)
            }
            keys.update({i: "сумма" for i, m in money.items() if m})
            # A row consisting of explicit label/value pairs is not a
            # column header. Preserve each cell's exact row citation, and keep
            # vertically continued fields bound only to an explicit work anchor.
            populated = [(i, v) for i, v in enumerate(values) if v]
            explicit = []
            if len(populated) >= 2 and len(populated) % 2 == 0:
                for (i, label), (j, value) in zip(populated[::2], populated[1::2]):
                    key = labels[i]
                    if (strict_pairs and j != i+1) or key not in ALIASES or value.lower().strip(" .:") in ALIASES:
                        explicit = []
                        break
                    explicit.append((key, value))
            # Once a header is established, two-column data may coincidentally
            # look like key/value cells, so only reset for multiple explicit pairs.
            if explicit and (not columns or len(explicit) >= 2):
                columns, header, currency = {}, {}, {}
                ambiguous_context = []
                anchors = [v for k, v in explicit if ALIASES[k] == "Работы"]
                if anchors:
                    pair_group = ref if len(anchors) == 1 else ""
                self.line(ref, " | ".join(values), extract_pairs=False)
                if len(anchors) > 1:
                    self.warnings.add(ref + " · несколько видов работ в одной строке: проверьте связи вручную")
                    continue
                for key, value in explicit:
                    self.fact(key, value, ref, pair_group)
                continue
            pair_group = ""
            # Generic tables have only one canonical quantity slot, without
            # an independent plan/actual/payment role for each cell. A header
            # containing different quantities, or a single qualified amount,
            # cannot be reduced to the last matching column or presented as an
            # unqualified actual quantity. Preserve the literal row + its
            # column context for search; specialized estimate scanning (above)
            # handles its independently identified layout.
            explicit_work = [i for i, label in enumerate(labels) if ALIASES.get(label) == "Работы"]
            name_columns = explicit_work or [
                i for i, label in enumerate(labels)
                if re.match(r"^(наименование|материал|позиция|работа|название|ресурс|товар|описание)", label)
            ]
            unit_columns = [
                i for i, label in enumerate(labels)
                if re.fullmatch(r"ед(иница)?\.?\s*(изм(ерения)?)?|единицы измерения", label)
            ]
            qty_columns = [
                i for i, label in enumerate(labels)
                if re.search(r"(?<!\w)(?:кол-?во|количество|объ[её]м|расход)(?!\w)", label)
            ]
            # Common neutral aliases may carry a unit suffix, but never a
            # qualifier such as «по плану», «выполнено», «к оплате» or
            # «проектный». Distinct columns remain raw, not typed claims.
            def neutral_quantity(label):
                return ALIASES.get(label) == "Объём" or bool(re.fullmatch(
                    r"(?:кол-?во|количество|объ[её]м|расход)(?: (?:работ|материалов|единиц))?"
                    r"(?:[, (]+(?:м[²³23]?|м[. ]?п[.]?|шт[.]?|кг|т|л|компл[.]?)[)]?)?",
                    label,
                ))
            ambiguous_header = bool(name_columns and qty_columns and (
                len(name_columns) != 1 or len(unit_columns) > 1 or len(qty_columns) != 1
                or not neutral_quantity(labels[qty_columns[0]])
            ))
            if ambiguous_header:
                skip = set(qty_columns)
                if len(name_columns) != 1:
                    skip.update(name_columns)
                if len(unit_columns) > 1:
                    skip.update(unit_columns)
                columns = {
                    i: k for i, k in keys.items()
                    if i not in skip and ALIASES.get(k) != "Объём"
                }
                if len(name_columns) == 1:
                    columns[name_columns[0]] = "работы"
                if len(unit_columns) == 1:
                    columns[unit_columns[0]] = "единица"
                header = {}
                currency = {i: m[1] for i, m in money.items() if m}
                ambiguous_context = [
                    dict(ref=f"{ref} · ячейка {i + 1}", text=value, relation="column-header")
                    for i, value in enumerate(values) if value and len(value) <= 100
                ][:12]
                self.line(ref, " | ".join(values).strip(" |"), extract_pairs=False)
                self.warnings.add(prefix + " · различающиеся или уточнённые столбцы количества: единый объём не выделен; смотрите оригинал.")
                continue
            if any(money.values()):
                currency = {i: m[1] for i, m in money.items() if m}
            before = len(self.lines)
            self.line(
                ref,
                " | ".join(values).strip(" |"),
                extract_pairs=not (columns or header or len(keys) >= 2),
            )
            if len(keys) >= 2 and (
                (any(ALIASES.get(k) == "Работы" for k in keys.values()) and not any(ALIASES.get(k) in {"Объём", "Сумма"} for k in keys.values()))
                or any(
                k
                in (
                    "дата",
                    "дата работ",
                    "дата монтажа",
                    "опора",
                    "номер опоры",
                    "партия",
                    "полномочия",
                )
                for k in keys.values()
                )
            ):
                header = {}
                columns = keys
                ambiguous_context = []
                continue
            found = {}
            for i, label in enumerate(labels):
                if ALIASES.get(label) == "Работы" or not explicit_work and re.match(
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
            if "name" in found and (
                "qty" in found or any(ALIASES[k] == "Сумма" for k in keys.values())
            ):
                columns = {**keys, found["name"]: "работы"}
                ambiguous_context = []
                if "qty" in found:
                    columns[found["qty"]] = "объем"
                if "unit" in found:
                    columns[found["unit"]] = "единица"
                header = found if len(found) == 3 else {}
                continue
            if ambiguous_context and len(self.lines) > before:
                self.lines[-1]["context"] = ambiguous_context[:]
            if columns:
                for i, k in columns.items():
                    if i < len(values):
                        value = values[i]
                        if k == "сумма" and i in currency and value and quantity(value):
                            value += " " + currency[i]
                        self.fact(k, value, ref, ref)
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

    def image(self, image, ref, first=1, *, layout_retry=False):
        self.ocr = True
        remaining = self.ocr_deadline - time.monotonic()
        if self.ocr_calls >= 12 or remaining < 2:
            self.ocr_budget_hit = True
            self.warnings.add(ref + " · не выполнено OCR: исчерпан лимит распознавания страницы")
            return 0
        if image.width * image.height > 22_000_000:
            raise ValueError("Слишком большое изображение")
        image.thumbnail((2700, 2700))
        from .ocr_orientation import (
            orientation_candidates, recognition_quality, weak_recognition,
            needs_orientation_retry, better_recognition, needs_layout_retry,
            better_layout_recognition,
        )
        cmd = [
            "tesseract", "stdin", "stdout", "--tessdata-dir", str(DATA),
            "-l", "rus", "--psm", "6", "-c", "tessedit_create_tsv=1",
        ]
        if not (DATA / "rus.traineddata").is_file():
            self.warnings.add(ref + " · OCR не завершено: не установлены русские данные OCR")
            return 0
        # Multiple candidate orientations share the old per-image time cap and
        # each attempt is charged to the existing worker OCR call budget.
        image_deadline = min(self.ocr_deadline, time.monotonic() + 18)
        groups, quality, chosen_angle = {}, (0., 0., 0), 0
        for attempt, angle in enumerate(orientation_candidates(image)):
            remaining = image_deadline - time.monotonic()
            if self.ocr_calls >= 12 or remaining < 2:
                break
            if attempt and not needs_orientation_retry(quality):
                break
            # Third orientation is only a last chance for truly weak OCR.
            if attempt >= 2 and not weak_recognition(quality):
                break
            oriented = image.rotate(angle, expand=True) if angle else image
            out = io.BytesIO()
            oriented.convert("RGB").save(out, format="PNG")
            remaining = image_deadline - time.monotonic()
            if remaining <= 1:
                break
            self.ocr_calls += 1
            try:
                proc = subprocess.run(
                    cmd, input=out.getvalue(), capture_output=True,
                    timeout=remaining, check=True,
                    env={**os.environ, "OMP_THREAD_LIMIT": "1"},
                )
            except (subprocess.SubprocessError, OSError):
                if not groups:
                    self.warnings.add(ref + " · OCR не завершено: проверьте оригинал")
                break
            candidate = {}
            # TSV confidence describes recognition, not factual correctness.
            for row in proc.stdout.decode().splitlines()[1:]:
                parts = row.split("\t", 11)
                if len(parts) != 12 or parts[0] != "5" or not parts[11].strip():
                    continue
                candidate.setdefault(tuple(parts[1:5]), []).append((parts[11], float(parts[10])))
            candidate_quality = recognition_quality(candidate)
            if not attempt or better_recognition(candidate_quality, quality):
                groups, quality, chosen_angle = candidate, candidate_quality, angle
        # The default single-block mode can merge logos and headings in
        # standalone document scans. Try automatic page segmentation once,
        # on the chosen orientation, within the same deadline and call budget.
        # Never mix two competing OCR layouts or create more confident facts
        # from a cropped fragment. PDF/table-region paths remain unchanged.
        remaining = image_deadline - time.monotonic()
        if layout_retry and needs_layout_retry(quality) and self.ocr_calls < 12 and remaining >= 3:
            oriented = image.rotate(chosen_angle, expand=True) if chosen_angle else image
            out = io.BytesIO()
            oriented.convert("RGB").save(out, format="PNG")
            remaining = image_deadline - time.monotonic()
            if remaining >= 2:
                self.ocr_calls += 1
                try:
                    alternative = cmd.copy()
                    alternative[alternative.index("--psm") + 1] = "3"
                    proc = subprocess.run(alternative, input=out.getvalue(), capture_output=True,
                                          timeout=remaining, check=True,
                                          env={**os.environ, "OMP_THREAD_LIMIT": "1"})
                    candidate = {}
                    for row in proc.stdout.decode().splitlines()[1:]:
                        parts = row.split("\t", 11)
                        if len(parts) == 12 and parts[0] == "5" and parts[11].strip():
                            candidate.setdefault(tuple(parts[1:5]), []).append((parts[11], float(parts[10])))
                    candidate_quality = recognition_quality(candidate)
                    if better_layout_recognition(candidate_quality, quality):
                        groups, quality = candidate, candidate_quality
                except (subprocess.SubprocessError, OSError, ValueError):
                    pass  # The first complete recognition remains usable.
        weak = weak_recognition(quality)
        if weak:
            self.warnings.add(ref + " · низкая уверенность OCR: текст прочитан ненадёжно, сверьте оригинал")
        for n, words in enumerate(groups.values(), first):
            loc = f"{ref} · {n}"
            self.line(loc, " ".join(word for word, _ in words), extract_pairs=not weak)
            if weak or min(conf for _, conf in words) < 75:
                self.uncertain.append(loc)
        return len(groups)

    def mixed_pdf_images(self, page, sheet, ref, text):
        """Read raster areas without a native text layer, not duplicated PDF text."""
        if not sheet.images:
            return
        w, h = page.get_size()
        if abs(w - sheet.width) > 2 or abs(h - sheet.height) > 2:
            self.warnings.add(ref + " · графика не прочитана: координаты страницы различаются")
            return
        # pdfplumber positions reflect page rotation. Render the same physical page.
        ox, oy = sheet.bbox[:2]
        regions = []
        small = []
        for item in sheet.images:
            x0, y0, x1, y1 = item["x0"], item["top"], item["x1"], item["bottom"]
            x0, y0 = max(ox, x0), max(oy, y0)
            x1, y1 = min(ox+w, x1), min(oy+h, y1)
            width, height = max(0, x1-x0), max(0, y1-y0)
            area = width * height
            bounds = (x0,y0,x1,y1)
            # A short raster schedule, stamp or drawing legend need not cover
            # 8% of the page to contain readable words. At the bounded render
            # scale a normally printed line in an 80 x 18 pt region is worth
            # attempting. Tiny graphics that may still contain words are
            # reported as unread, never counted as fully read text.
            if area >= .08*w*h or (width >= 80 and height >= 18):
                regions.append((area, bounds))
            elif width >= 20 and height >= 10:
                small.append(bounds)
        if not regions:
            self.warnings.add(ref + (" · графика не прочитана: область слишком мала для OCR" if small
                                    else " · проверьте графику рядом с текстом"))
            return
        if len(regions) > 4:
            self.warnings.add(ref + " · OCR ограничено четырьмя крупными областями")
        rendered = None
        seen = []
        covered = []
        number = len(text.splitlines()) + 1
        for area, bounds in sorted(regions, reverse=True)[:4]:
            x0,y0,x1,y1 = bounds
            if any(x0 >= a and y0 >= b and x1 <= c and y1 <= d for a,b,c,d in seen):
                continue
            seen.append(bounds)
            # Existing visible or hidden text in this raster region could be a
            # text layer for the scan. Never create competing OCR facts from it.
            if any(x0 <= (c["x0"]+c["x1"])/2 <= x1 and y0 <= (c["top"]+c["bottom"])/2 <= y1
                   for c in sheet.chars if c.get("text", "").strip()):
                self.warnings.add(ref + " · графика не прочитана: область пересекается с текстовым слоем")
                continue
            if rendered is None:
                rendered = page.render(scale=min(2.6, 2600/max(w,h))).to_pil().copy()
            sx,sy = rendered.width/w, rendered.height/h
            crop = rendered.crop(tuple(round(v) for v in ((x0-ox)*sx,(y0-oy)*sy,(x1-ox)*sx,(y1-oy)*sy)))
            count = self.image(crop, ref, number)
            number += count
            if not count:
                self.warnings.add(ref + " · текст графической области не распознан")
            else:
                covered.append(bounds)
                self.warnings.add(ref + " · смешанная страница: текст и OCR графики, сверьте оригинал")
        if any(not any(x0 >= a and y0 >= b and x1 <= c and y1 <= d for a,b,c,d in covered)
               for x0,y0,x1,y1 in small):
            self.warnings.add(ref + " · графика не прочитана: мелкая область вне распознанных частей")

    def read(self, ext, data, first_page=1, last_page=None):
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
        if ext == "doc":
            from .legacy import read_into

            read_into(self, data)
        elif ext == "docx":
            from docx import Document

            doc = Document(stream)
            from PIL import Image

            from fastapi import HTTPException
            from .forms import PART, inspect_word, visible_text_styles, xml

            self.layout, self.slots = inspect_word(data, ALIASES)
            # A reviewed upload may still contain Word-hidden native text,
            # including styles inherited from used ancestors. Do not index any
            # text, facts, table context or OCR from that ambiguous document.
            # Retain form coordinates only so the existing passive-render
            # validation can explain why its original layout cannot be used.
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                try:
                    visible_text_styles(
                        z, [xml(z.read(path)) for path in z.namelist() if PART.fullmatch(path)]
                    )
                except HTTPException:
                    self.warnings.add(
                        "Word содержит скрытый текст или скрытый используемый стиль. "
                        "Текст, таблицы и факты не включены в поиск; загрузите копию без скрытия текста."
                    )
                    return dict(
                        lines=[], layout=self.layout if self.slots else [], slots=self.slots,
                        facts=[], items=[], ocr=False, uncertain=[], warnings=sorted(self.warnings),
                    )
            for line in self.layout:
                if " · ячейка" not in line["ref"]:
                    self.line(line["ref"], line["text"])
            image_locations = {}
            from docx.table import _Cell
            from docx.oxml.ns import qn

            def table_rows(table, prefix, depth=0):
                """Read physical cells, preserving columns and vertical merge anchors."""
                metadata = {}
                heading = None
                header_cells = []
                previous = None
                vertical = {}
                anchor_text = {}
                nested = []
                grid_width = len(table.columns)
                if depth > 3 or grid_width > 120 or len(prefix) > 120:
                    self.warnings.add("Слишком сложная вложенная таблица Word не прочитана; проверьте оригинал.")
                    return

                def physical_rows():
                    nonlocal heading, previous, header_cells
                    for r, row in enumerate(table.rows, 1):
                        loc = f"{prefix} · строка {r}"
                        col = row.grid_cols_before
                        if not 0 <= col <= 120:
                            raise ValueError("Слишком широкая таблица Word")
                        values = [""] * col
                        cells = []
                        active = {}
                        for tc in row._tr.tc_lst:
                            c = _Cell(tc, table)
                            width = tc.grid_span
                            if width < 1 or col + width > 120:
                                raise ValueError("Слишком широкая таблица Word")
                            ref = f"{loc} · ячейка {col + 1}"
                            raw = " ".join(c.text.split())
                            merge = tc.vMerge
                            anchor = vertical.get(col) if merge == "continue" else ref
                            if width > 1 or merge:
                                self.warnings.add(f"{prefix} · объединённые ячейки прочитаны один раз; проверьте связи строк")
                            if merge == "continue":
                                raw = ""
                            elif merge == "restart" and raw:
                                anchor_text[ref] = raw
                            if merge:
                                for x in range(col, col + width):
                                    active[x] = anchor
                            cells.append(dict(ref=ref, column=col + 1, span=width,
                                              text=raw, anchor=anchor or ref))
                            values += [raw] + [""] * (width - 1)
                            for b in tc.iter(qn("a:blip")):
                                if next(b.iterancestors(qn("w:tc")), None) is not tc:
                                    continue
                                embed = b.get(qn("r:embed"))
                                if embed and embed in doc.part.related_parts:
                                    path = str(doc.part.related_parts[embed].partname).lstrip("/")
                                    image_locations.setdefault(path, set()).add(ref)
                            for j, child in enumerate(c.tables, 1):
                                nested.append((child, f"{ref} · таблица {j}"))
                            col += width
                        vertical.clear()
                        vertical.update(active)
                        values += [""] * max(0, grid_width - len(values))
                        populated = [c for c in cells if c["text"]]
                        context = []
                        relation = None
                        if heading:
                            context.append(heading)
                        for c in cells:
                            a = c["anchor"]
                            if a != c["ref"] and a in anchor_text and len(anchor_text[a]) <= 150:
                                entry = dict(ref=a, text=anchor_text[a], relation="merged-above")
                                if entry not in context:
                                    context.append(entry)
                        # A full-width lone cell is a structural heading candidate,
                        # not a claim that the document calls it a heading.
                        if len(populated) == 1 and populated[0]["span"] == grid_width:
                            current = populated[0]
                            if (len(current["text"]) <= 120 and current["text"].casefold().strip(" .:") not in ALIASES
                                    and not re.search(r"[.!?:]$", current["text"])):
                                heading_candidate = dict(ref=current["ref"], text=current["text"], relation="section")
                            else:
                                heading_candidate = None
                        else:
                            heading_candidate = None
                        # Adjacent rows with one cell occupying the same column span
                        # can be a label/value pair. For unknown labels only offer
                        # searchable context: no field or fact is fabricated.
                        if previous and len(populated) == 1:
                            current = populated[0]
                            label = previous["text"].strip(" .:")
                            if (previous["column"] == current["column"] and previous["span"] == current["span"]
                                    and len(label) <= 100 and len(current["text"]) <= 500
                                    and (previous["text"].endswith(":") or label.casefold() in ALIASES)
                                    and not current["text"].endswith(":")
                                    and current["text"].casefold().strip(" .:") not in ALIASES):
                                relation = (label, current["text"])
                                context.append(dict(ref=previous["ref"], text=previous["text"], relation="label-above"))
                        # Explicit repeated table headers or rows consisting of
                        # multiple labelled columns provide alignment, not facts.
                        props = row._tr.find(qn("w:trPr"))
                        flag = props.find(qn("w:tblHeader")) if props is not None else None
                        explicit_header = flag is not None and flag.get(qn("w:val"), "true").lower() not in ("false", "0", "off")
                        labelled_columns = len(populated) >= 2 and all(
                            len(c["text"]) <= 100 and (c["text"].endswith(":") or c["text"].casefold().strip(" .:") in ALIASES)
                            for c in populated
                        )
                        if heading_candidate and not relation:
                            context = [c for c in context if c["relation"] != "section"]
                            heading = heading_candidate
                            header_cells = []
                        elif explicit_header or labelled_columns:
                            header_cells = populated if len(populated) >= 2 else []
                        else:
                            for c in populated:
                                column_header = next((h for h in header_cells if h["column"] == c["column"] and h["span"] == c["span"]), None)
                                if column_header:
                                    c["header"] = column_header["ref"]
                                    context.append(dict(ref=column_header["ref"], text=column_header["text"], relation="column-header"))
                        previous = populated[0] if len(populated) == 1 and not relation else None
                        metadata[loc] = (cells, context, relation)
                        yield values

                before = len(self.lines)
                self.table(physical_rows(), prefix)
                for line in self.lines[before:]:
                    if line["ref"] not in metadata:
                        continue
                    cells, context, relation = metadata[line["ref"]]
                    line["cells"] = cells
                    if context:
                        line["context"] = context[:6]
                    if relation and not any(f["ref"] == line["ref"] for f in self.facts):
                        # A vertical pair at explicit coordinates remains pending.
                        # Bind only to its own row, never the neighbouring act.
                        self.fact(*relation, line["ref"], line["ref"])
                for child, child_prefix in nested:
                    table_rows(child, child_prefix, depth + 1)

            for i, table in enumerate(doc.tables, 1):
                table_rows(table, f"Таблица {i}")
            # Keep table coordinates for maps, even when a label was in another cell.
            for l in self.layout:
                if " · ячейка" in l["ref"] and any(
                    s["ref"] == l["ref"] for s in self.slots
                ):
                    self.line(l["ref"], l["text"], False)
            if not self.slots:
                self.layout = []
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for i, name in enumerate(
                    n for n in z.namelist() if n.startswith("word/media/")
                ):
                    if i >= 8:
                        self.warnings.add("Проверены первые 8 встроенных изображений.")
                        break
                    ref = f"Рисунок Word {i + 1}"
                    locations = sorted(image_locations.get(name, ()))
                    if len(locations) == 1 and len(locations[0]) <= 100:
                        ref += " · " + locations[0]
                    elif locations:
                        self.warnings.add(ref + " · изображение используется в нескольких ячейках; точная связь не установлена")
                    before = len(self.lines)
                    start_facts = len(self.facts)
                    try:
                        image = Image.open(io.BytesIO(z.read(name)))
                        self.image(image, ref)
                    except (
                        ValueError,
                        OSError,
                        subprocess.SubprocessError,
                        Image.DecompressionBombError,
                    ):
                        pass
                    image_facts = self.facts[start_facts:]
                    anchors = sum(f["key"] == "Работы" for f in image_facts)
                    for f in image_facts:
                        f["group"] = ref if anchors <= 1 else f["ref"]
                    if image_facts:
                        self.warnings.add(ref + " · OCR текста рисунка; связь с соседней строкой акта не установлена")
                    if len(self.lines) == before:
                        self.warnings.add(ref + " · текст не распознан")
        elif ext == "xlsx":
            from openpyxl import load_workbook
            from hashlib import sha256
            from .estimate_grid import Scanner, POLICY, MAX_RECORDS, monetary_number_format

            estimate_recognized = False
            estimate_incomplete = False
            estimate_records = []
            for name in zipfile.ZipFile(io.BytesIO(data)).namelist():
                if name.startswith("xl/media/"):
                    self.warnings.add("Встроенная графика Excel не прочитана.")
                    break
            wb = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for sheet in wb:
                    if sheet.sheet_state != "visible":
                        self.warnings.add(sheet.title + " · скрытый лист не прочитан")
                        continue
                    hidden_rows, hidden_cols, formulas, default_hidden, explicit = xlsx_visibility(z, sheet._worksheet_path)
                    if hidden_rows or hidden_cols or default_hidden:
                        self.warnings.add(sheet.title + " · скрытые строки и столбцы исключены из поиска")
                    formula_rows = set()
                    missing_formula = False
                    hidden_format = False
                    estimate_scan = Scanner(sheet.title, hidden_columns={c-1 for c in hidden_cols})

                    def visible_rows():
                        nonlocal missing_formula, hidden_format
                        for r, row in enumerate(sheet.iter_rows(
                            values_only=False, max_col=min(120, sheet.max_column or 120)
                        ), 1):
                            if r in hidden_rows or (default_hidden and r not in explicit):
                                estimate_scan.feed(r, [])
                                yield []  # Keep the real physical row number.
                                continue
                            values = []
                            opaque = set()
                            for c, value in enumerate(row, 1):
                                if c in hidden_cols:
                                    opaque.add(c-1)
                                    values.append(None)
                                    continue
                                number_format=str(getattr(value,"number_format",""))
                                if monetary_number_format(value.value, number_format):
                                    # Price/percent display formatting is not
                                    # a literal physical quantity if it
                                    # mistakenly occupies an essential cell.
                                    opaque.add(c-1)
                                if number_format.replace(" ","") == ";;;":
                                    hidden_format = True
                                    opaque.add(c-1)
                                    values.append(None)
                                    continue
                                if (r,c) in formulas:
                                    opaque.add(c-1)
                                    formula_rows.add(r)
                                    if value.value is None:
                                        missing_formula = True
                                values.append(value.value)
                            estimate_scan.feed(r, values, opaque)
                            yield values
                    before = len(self.lines)
                    self.table(visible_rows(), sheet.title, strict_pairs=True, estimate_scan=estimate_scan)
                    if estimate_scan.recognized:
                        estimate_recognized = True
                        estimate_incomplete |= estimate_scan.incomplete
                        if len(estimate_records) + len(estimate_scan.records) > MAX_RECORDS:
                            estimate_incomplete=True
                        else:
                            estimate_records.extend(estimate_scan.records)
                    if hidden_format:
                        self.warnings.add(sheet.title + " · ячейки со скрывающим форматом исключены из поиска")
                    if formula_rows:
                        self.warnings.add(sheet.title + " · значения формул из сохранённого кэша, не пересчитаны; сверьте оригинал")
                        formula_refs = {f"{sheet.title} · строка {r}" for r in formula_rows}
                        self.uncertain.extend(l["ref"] for l in self.lines[before:] if l["ref"] in formula_refs)
                    if missing_formula:
                        self.warnings.add(sheet.title + " · часть формул не имеет сохранённого значения; эти ячейки пропущены")
                    if (sheet.max_column or 0) > 120:
                        self.warnings.add("Прочитаны первые 120 столбцов.")
            wb.close()
            if estimate_recognized:
                self.native_estimate = {
                    "policy": POLICY,"digest":sha256(data).hexdigest(),
                    "complete":not estimate_incomplete,
                    "records":estimate_records if not estimate_incomplete else [],
                }
        elif ext == "pdf":
            import pdfplumber
            import pypdfium2 as pdf

            with pdf.PdfDocument(data) as doc:
                total = len(doc)
                limit = min(total, PDF_MAX_PAGES, last_page or PDF_MAX_PAGES)
                if not 1 <= first_page <= limit:
                    raise ValueError("Нет запрошенной страницы PDF")
                with pdfplumber.open(stream, pages=range(first_page, limit + 1)) as tabular:
                    completed = first_page - 1
                    incomplete = []
                    deadline = time.monotonic() + 38
                    for i in range(first_page - 1, limit):
                        if time.monotonic() > deadline or (i > first_page - 1 and (self.ocr_calls >= 12 or time.monotonic() > self.ocr_deadline - 2)):
                            break
                        page = doc[i]
                        sheet = tabular.pages[i - first_page + 1]
                        ref = f"Стр. {i + 1}"
                        before = len(self.lines)
                        self.ocr_budget_hit = False
                        warnings_before = self.warnings.copy()
                        checkpoint = (self.chars, len(self.lines), len(self.facts), len(self.items), len(self.uncertain))
                        try:
                            text_page = page.get_textpage()
                            try:
                                text = text_page.get_text_bounded()
                                if text.strip() and pdf_native_needs_raster(text_page):
                                    self.warnings.add(ref + " · невидимый или маскированный текстовый слой не включён; OCR изображения страницы")
                                    text = ""
                            finally:
                                text_page.close()
                            if text.strip():
                                self.line(ref, text)
                                if re.search(
                                    r"(?i)наименование|объ[её]м|количество|единиц|кол-во|дата работ|работы|материал|сертификат",
                                    text,
                                ):
                                    for n, table in enumerate(sheet.extract_tables(), 1):
                                        self.table(table, f"{ref} · таблица {n}")
                            else:
                                self.image(
                                    page.render(scale=min(2.6, 2600 / max(page.get_size()))).to_pil(),
                                    ref,
                                )
                            if len(self.lines) == before:
                                self.warnings.add(ref + " · текст не распознан")
                            if text.strip() and sheet.images:
                                self.mixed_pdf_images(page, sheet, ref, text)
                            if self.ocr_budget_hit and i > first_page - 1:
                                # Retry this page in a fresh process, not a partial merge.
                                raise TextBudgetExceeded("Лимит OCR текущей части")
                            if len(self.lines) == before or any(
                                any(mark in w for mark in PDF_INCOMPLETE_MARKERS)
                                for w in self.warnings - warnings_before
                            ):
                                incomplete.append(i + 1)
                        except TextBudgetExceeded:
                            # Never leave a partially indexed page looking complete.
                            self.chars, a, b, c, d = checkpoint
                            del self.lines[a:]
                            del self.facts[b:]
                            del self.items[c:]
                            del self.uncertain[d:]
                            self.warnings = warnings_before
                            break
                        finally:
                            page.close()
                            sheet.close()
                        completed = i + 1
                    self.pdf_coverage = dict(total=total, first=first_page, completed=completed, incomplete=incomplete)
                    if last_page is None and completed < total:
                        self.warnings.add(
                            f"PDF прочитан частично: обработано страниц {completed} из {total}. "
                            f"Страницы {completed + 1}–{total} не прочитаны. "
                            "Для полного чтения загрузите оставшиеся страницы отдельным PDF; оригинал сохранён."
                        )
        elif ext in ("jpg", "jpeg", "png"):
            from PIL import Image, ImageOps

            image = Image.open(stream)
            if image.width * image.height > 22_000_000:
                raise ValueError("Слишком большое изображение")
            self.image(ImageOps.exif_transpose(image), "Скан", layout_retry=True)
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
        visible = {}
        if ext == 'docx' and not self.warnings and not self.ocr and not self.uncertain:
            from .draft_visible_word import manifest
            visible = manifest(data, ALIASES)
        return dict(
            lines=self.lines,
            **({'provisional_visibility': visible} if visible else {}),
            layout=self.layout,
            slots=self.slots,
            facts=self.facts,
            items=self.items,
            ocr=self.ocr,
            uncertain=self.uncertain,
            warnings=sorted(self.warnings),
            **({"pdf_coverage": self.pdf_coverage} if self.pdf_coverage else {}),
            **({"native_estimate": self.native_estimate} if self.native_estimate else {}),
        )


def parser_environment():
    if sys.platform != "win32":
        return None  # Linux inherits the OS sandbox and existing behavior.
    # Do not expose arbitrary provider credentials or proxy variables to
    # Windows parser/OCR children. This is not an OS network prohibition.
    permitted = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PROGRAMFILES",
                 "PROGRAMFILES(X86)", "PROGRAMDATA"}
    env = {key: value for key, value in os.environ.items() if key.upper() in permitted}
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    return env


def extract(name, data, progress=None):
    ext = name.rsplit(".", 1)[-1].lower()
    require(
        ext in EXTENSIONS and "." in name,
        "Нужен PDF, DOC, DOCX, XLSX, CSV, TXT, PNG или JPEG",
    )
    require(bool(data), "Файл пуст")
    require(len(data) <= MAX_BYTES, MAX_FILE_MESSAGE, 413)
    if ext in {"docx", "xlsx"}:
        require(zipfile.is_zipfile(io.BytesIO(data)),
                "Расширение файла не соответствует формату Office или файл повреждён. Сохраните его как " + ext.upper() + ".", 400)
    try:
        if ext == "pdf":
            return extract_pdf(data, progress)
        return parse_worker(ext, data)
    except ValueError as exc:
        require(False, str(exc))


def parse_worker(ext, data, *args, timeout=60):
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "server.extraction", ext, *map(str, args)],
            input=data,
            capture_output=True,
            check=False,
            timeout=timeout,
            env=parser_environment(),
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Обработка части заняла больше минуты.") from exc
    if proc.returncode != 0:
        raise ValueError("Не удалось прочитать файл. Проверьте формат, размер и защиту паролем.")
    result = json.loads(proc.stdout)
    if "error" in result:
        raise ValueError(result["error"])
    return result


def pdf_page_number(ref):
    match = re.match(r"Стр\. (\d+)(?: · |$)", ref) if isinstance(ref, str) else None
    return int(match[1]) if match else None


def pdf_row_page(key, entry):
    return pdf_page_number(entry if key == "uncertain" else entry["ref"])


def pdf_page_rows(part, first, completed):
    # A worker may return physical pages only in its requested interval.
    pages = {n: {key: [] for key in PDF_PAGE_KEYS} for n in range(first, completed + 1)}
    for key in PDF_PAGE_KEYS:
        for entry in part[key]:
            n = pdf_row_page(key, entry)
            if n not in pages:
                raise ValueError("Некорректная ссылка на страницу PDF")
            pages[n][key].append(entry)
    return pages


def pdf_page_replacement(result, page, fresh):
    """Build a replacement, never discard evidence already extracted.

    A completed retry is not proof of factual correctness. Keep every
    existing line, item, fact and uncertainty reference exactly, and require
    additional text before replacing the page. A different OCR reading or
    regrouping is not a demonstrated improvement; leave it incomplete.
    """
    old = {key: [entry for entry in result[key] if pdf_row_page(key, entry) == page]
           for key in PDF_PAGE_KEYS}
    if len(fresh["lines"]) <= len(old["lines"]):
        return None
    # Preserve multiplicity as well as identity (duplicate source text may
    # legitimately occur). The global fact cap is not a reason to discard
    # other pages' existing facts, even if the retry extracts more.
    def counts(rows):
        return Counter(json.dumps(row, ensure_ascii=False, sort_keys=True) for row in rows)

    for key in PDF_PAGE_KEYS:
        if counts(old[key]) - counts(fresh[key]):
            return None
    refs = {line["ref"] for line in fresh["lines"]}
    if (len(refs) != len(fresh["lines"])
            or any(set(line) != {"ref", "text"} or
                   not isinstance(line["text"], str) or not line["text"].strip() or
                   not (line["ref"] == f"Стр. {page}" or line["ref"].startswith(f"Стр. {page} · "))
                   for line in fresh["lines"])
            or any(set(fact) != {"ref", "key", "value", "raw", "state", "group"} or
                   fact["state"] != "pending" or fact["raw"] != fact["value"] or
                   fact["ref"] not in refs or fact["key"] not in KEYS or
                   not isinstance(fact["value"], str) or not 0 < len(fact["value"]) <= 500 or
                   not isinstance(fact["group"], str) or
                   (fact["group"] and not (fact["group"] == f"Стр. {page}" or
                                           fact["group"].startswith(f"Стр. {page} · ")))
                   for fact in fresh["facts"])
            or any(set(item) != {"ref", "name", "unit", "qty"} or item["ref"] not in refs or
                   any(not isinstance(item[k], str) or not item[k] for k in ("name", "unit", "qty")) or
                   quantity(item["qty"]) != item["qty"] for item in fresh["items"])
            or any(ref not in refs for ref in fresh["uncertain"])):
        return None
    if (sum(len(line["text"]) for line in result["lines"])
            - sum(len(line["text"]) for line in old["lines"])
            + sum(len(line["text"]) for line in fresh["lines"]) > PDF_TOTAL_TEXT_CHARS
            or len(result["lines"]) - len(old["lines"]) + len(fresh["lines"]) > PDF_TOTAL_TEXT_LINES
            or len(result["items"]) - len(old["items"]) + len(fresh["items"]) > 1000
            or len(result["facts"]) - len(old["facts"]) + len(fresh["facts"]) > 250):
        return None
    # Merge by page, preserving the worker's within-page row order, not by
    # lexicographic reference (page 10 must never precede page 2).
    return {
        key: ([entry for entry in result[key] if pdf_row_page(key, entry) < page]
              + fresh[key]
              + [entry for entry in result[key] if pdf_row_page(key, entry) > page])
        for key in PDF_PAGE_KEYS
    }


def retry_incomplete_pdf_pages(data, result, warnings, incomplete, total, completed,
                               deadline, progress, *, retry_progress=None, skip_missing_language=True):
    retry_deadline = min(deadline, time.monotonic() + PDF_RETRY_SECONDS)
    recovered = set()
    attempted = 0
    planned = incomplete[:PDF_RETRY_MAX_PAGES]
    if retry_progress:
        retry_progress(0, len(planned))
    for page in planned:
        remaining = retry_deadline - time.monotonic()
        if remaining < PDF_RETRY_WORKER_SECONDS:
            break
        # Inside one extraction, missing language data is not transient.
        # An explicit later reread may follow an OCR installation/repair.
        if skip_missing_language and any(pdf_page_number(w) == page and "не установлен русский язык OCR" in w
                                         for w in warnings):
            continue
        # Main-pass progress still counts physical pages already visited.
        # Targeted reread has a separate attempted-page count and checks
        # cancellation both before and after each worker.
        if progress:
            progress(completed, total)
        if retry_progress:
            retry_progress(attempted, len(planned))
        remaining = retry_deadline - time.monotonic()
        # Unlike the required first traversal, an optional recovery need
        # not start a worker with a shortened parent timeout (its OCR child
        # may still be running when the parent is killed on Linux).
        if remaining < PDF_RETRY_WORKER_SECONDS:
            break
        try:
            part = parse_worker("pdf", data, page, page,
                                timeout=PDF_RETRY_WORKER_SECONDS)
            if time.monotonic() >= retry_deadline:
                break
            coverage = part["pdf_coverage"]
            retry_warnings = part["warnings"]
            retry_ocr = part["ocr"]
            if (set(coverage) != {"total", "first", "completed", "incomplete"}
                    or any(type(coverage[k]) is not int for k in ("total", "first", "completed"))
                    or coverage["total"] != total or coverage["first"] != page
                    or coverage["completed"] != page or coverage["incomplete"] != []
                    or not isinstance(retry_ocr, bool) or not isinstance(retry_warnings, list)
                    or part["layout"] != [] or part["slots"] != [] or part.get("provisional_visibility")
                    or any(not isinstance(w, str) or pdf_page_number(w) not in (None, page)
                           or (w.startswith("Стр.") and pdf_page_number(w) != page)
                           or w.startswith(("PDF прочитан частично", "Текст не найден.", "PDF: неполное распознавание страниц "))
                           or any(mark in w for mark in PDF_INCOMPLETE_MARKERS)
                           for w in retry_warnings)):
                continue
            fresh = pdf_page_rows(part, page, page)[page]
            replacement = pdf_page_replacement(result, page, fresh)
        except (ValueError, KeyError, TypeError, AttributeError, OSError):
            # An invalid/failed optional retry does not erase the original
            # partial extraction, or turn it into a successful page.
            continue
        finally:
            attempted += 1
            if retry_progress:
                retry_progress(attempted, len(planned))
        if replacement is None:
            continue
        result.update(replacement)
        result["ocr"] |= retry_ocr
        # Keep general limits, other pages' warnings and the recovered
        # page's nonfailure cautions (e.g. hidden native layer or OCR).
        warnings.difference_update(
            w for w in list(warnings) if pdf_page_number(w) == page
            and any(mark in w for mark in PDF_INCOMPLETE_MARKERS)
        )
        warnings.update(w for w in retry_warnings if not w.startswith("Текст не найден."))
        recovered.add(page)
    if progress and incomplete:
        progress(completed, total)
    return [page for page in incomplete if page not in recovered]


def extract_pdf(data, progress=None):
    """Only child workers parse the PDF. Merge whole physical pages, in order."""
    result = dict(lines=[], layout=[], slots=[], facts=[], items=[], ocr=False, uncertain=[], warnings=[])
    warnings = set()
    incomplete = []
    deadline = time.monotonic() + PDF_GLOBAL_SECONDS
    total = None
    first = 1
    chars = 0
    batch_size = PDF_BATCH_PAGES
    reduced_batch = False
    while first <= min(total or PDF_MAX_PAGES, PDF_MAX_PAGES):
        remaining = deadline - time.monotonic()
        if remaining <= 1:
            break
        stop = min(first + batch_size - 1, total or PDF_MAX_PAGES, PDF_MAX_PAGES)
        try:
            part = parse_worker("pdf", data, first, stop, timeout=min(60, remaining))
        except (ValueError, json.JSONDecodeError) as exc:
            if isinstance(exc.__cause__, subprocess.TimeoutExpired):
                # A slow Windows CPU or concurrent OCR can exhaust a multi-page
                # worker. Retry the same physical interval at progressively
                # smaller size, never label a timed-out original corrupt.
                count=stop-first+1
                if count>1 and deadline-time.monotonic()>1:
                    batch_size=max(1,count//2)
                    reduced_batch=True
                    continue
                if total is not None:
                    warnings.add(f"Стр. {first} · OCR не завершено: превышено время обработки страницы")
                    incomplete.append(first)
                    first+=1
                    batch_size=1
                    reduced_batch=True
                    if progress:progress(first-1,total)
                    continue
            if total is None:
                raise
            warnings.add(f"Стр. {first}–{stop} · обработка части не завершена")
            break
        coverage = part["pdf_coverage"]
        if total is None:
            total = coverage["total"]
        if coverage["total"] != total or coverage["first"] != first or not first <= coverage["completed"] + 1 <= stop + 1:
            raise ValueError("Некорректный результат чтения PDF")
        if coverage["completed"] < first:
            break
        # All line/fact/item/uncertainty references start with the physical page.
        # Keep a page atomic under the global character/line/position limits.
        page_rows = pdf_page_rows(part, first, coverage["completed"])
        for n, rows in page_rows.items():
            page_chars = sum(len(l["text"]) for l in rows["lines"])
            if chars + page_chars > PDF_TOTAL_TEXT_CHARS or len(result["lines"]) + len(rows["lines"]) > PDF_TOTAL_TEXT_LINES or len(result["items"]) + len(rows["items"]) > 1000:
                break
            chars += page_chars
            for key in ("lines", "items", "uncertain"):
                result[key].extend(rows[key])
            space = 250 - len(result["facts"])
            if len(rows["facts"]) > space:
                warnings.add("Извлечены первые 250 полей. Остальные доступны как текст, проверьте оригинал.")
            result["facts"].extend(rows["facts"][:space])
            if n in coverage["incomplete"]:
                incomplete.append(n)
            first = n + 1
        warnings.update(w for w in part["warnings"] if not w.startswith("Текст не найден."))
        result["ocr"] |= part["ocr"]
        preferred = PDF_BATCH_PAGES if part["ocr"] else PDF_NATIVE_BATCH_PAGES
        batch_size = min(batch_size,preferred) if reduced_batch else preferred
        if progress:
            progress(first - 1, total)
        if first <= coverage["completed"]:
            break
    if total is None:
        raise ValueError("Не удалось определить количество страниц PDF")
    if incomplete:
        incomplete = retry_incomplete_pdf_pages(
            data, result, warnings, incomplete, total, first - 1, deadline, progress
        )
    if first <= total:
        warnings.add(f"PDF прочитан частично: обработано страниц {first - 1} из {total}. Страницы {first}–{total} не прочитаны. Для полного чтения загрузите оставшиеся страницы отдельным PDF; оригинал сохранён.")
    if incomplete:
        warnings.add("PDF: неполное распознавание страниц " + ", ".join(map(str, incomplete)) + ". Сверьте оригинал.")
    result["pdf_coverage"] = dict(total=total, first=1, completed=first - 1, incomplete=incomplete)
    if not result["lines"]:
        warnings.add("Текст не найден. Проверьте оригинал или добавьте поля вручную.")
    result["warnings"] = sorted(warnings)
    return result


def render_scan(data, ext, page):
    require(
        ext in ("png", "jpg", "jpeg", "pdf") and 1 <= page <= PDF_MAX_PAGES,
        "Нет изображения страницы",
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "server.extraction", ext, str(page)],
            input=data,
            timeout=18,
            capture_output=True,
            check=False,
            env=parser_environment(),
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
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (1_500_000_000, 1_500_000_000))
        resource.setrlimit(resource.RLIMIT_CPU, (45, 48))
    elif sys.platform == "win32":
        from .windows_limits import limit_worker

        limit_worker(1_500_000_000, 48, 4)
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) == 3:
        raster(sys.stdin.buffer.read(), sys.argv[1], int(sys.argv[2]))
        sys.exit(0)
    try:
        print(
            json.dumps(
                Reader().read(sys.argv[1], sys.stdin.buffer.read(), *map(int, sys.argv[2:])), ensure_ascii=False
            )
        )
    except (ValueError, IndexError) as e:
        message = (
            str(e)
            if type(e) in (ValueError, TextBudgetExceeded) and str(e) and str(e)[0].isupper()
            else "Файл повреждён или имеет неверный формат."
        )
        print(json.dumps(dict(error=message[:160])))
