"""Clean derivative DOCX packaging for unsigned document outputs.

Original bytes remain in the private document base. Preserve visible form
geometry and field coordinates; remove unmistakable old signature graphics,
strip prior editing metadata, and refuse ambiguous non-stationery graphics.
"""
import io
import posixpath
import re
import zipfile
from pathlib import PurePosixPath
from functools import lru_cache
from docx import Document
from urllib.parse import unquote

from lxml import etree as ET
from PIL import Image

from . import forms
from .projects import require

W=forms.W
R="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
WP="{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
A="{http://schemas.openxmlformats.org/drawingml/2006/main}"
CP="{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}"
DC="{http://purl.org/dc/elements/1.1/}"
MARKER="BIS-DRAFT-PRIVACY-V1"
SIGN=re.compile(r"подпис|signature|stamp|печать|штамп|^\s*(?:с уважением|генеральный директор|директор|руководитель)\b",re.I)
LOGO=re.compile(r"\b(?:logo|логотип)\b",re.I)
CORE=(f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      f'<cp:coreProperties xmlns:cp="{CP[1:-1]}" xmlns:dc="{DC[1:-1]}">'
      f'<dc:title>Черновик BIS</dc:title><dc:creator>BIS</dc:creator>'
      f'<dc:description>{MARKER}</dc:description></cp:coreProperties>').encode()
APP=b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Application>BIS</Application></Properties>'


def _xml(root):
    return ET.tostring(root,encoding="UTF-8",xml_declaration=True,standalone=True)


def _rel_source(path):
    if path=="_rels/.rels":
        return ""
    p=PurePosixPath(path)
    return str(p.parent.parent/(p.name[:-5]))


def _target(part,target):
    target=unquote(target)
    return posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(posixpath.dirname(part), target))


def _rels_path(part):
    p=PurePosixPath(part)
    return str(p.parent/"_rels"/(p.name+".rels"))


def _parent_paragraph(node):
    return next(node.iterancestors(W+"p"),None)


def _signature_context(node):
    descriptions=" ".join((n.get("descr","")+" "+n.get("title","")+" "+n.get("name",""))
                          for n in node.iter(WP+"docPr"))
    if SIGN.search(descriptions):
        return True
    p=_parent_paragraph(node)
    if p is None:
        return False
    if SIGN.search(forms.content(p)):
        return True
    for prev in p.itersiblings(preceding=True):
        if prev.tag!=W+"p":
            break
        text=forms.content(prev).strip()
        if text:
            return bool(SIGN.search(text))
    return False


def _safe_logo(node,part, trusted_derived=False):
    if node.tag!=W+"drawing" or _signature_context(node):
        return False
    containers=[n for n in node if n.tag in {WP+"inline",WP+"anchor"}]
    if len(containers)!=1:
        return False
    p=_parent_paragraph(node)
    if p is None:
        return False
    # A header belongs to stationery; a body graphic qualifies only before
    # any content, in the first standalone body paragraph. No footer logos
    # are guessed and no later image can silently survive.
    if part=="word/document.xml":
        if p.getparent().tag!=W+"body" or any(
                n.tag==W+"tbl" or n.tag==W+"p" and forms.content(n).strip()
                for n in p.itersiblings(preceding=True)):
            return False
        descriptions=" ".join((n.get("descr","")+" "+n.get("title","")+" "+n.get("name","")) for n in node.iter(WP+"docPr"))
        if not trusted_derived and not LOGO.search(descriptions):
            return False
        # The image must physically be near the top, not a signature floating
        # at the bottom from an early anchor.
    elif not re.fullmatch(r"word/header\d*\.xml",part):
        descriptions=" ".join((n.get("descr","")+" "+n.get("title","")+" "+n.get("name","")) for n in node.iter(WP+"docPr"))
        if not re.fullmatch(r"word/footer\d*\.xml",part) or not LOGO.search(descriptions):
            return False
    container=containers[0]
    if container.tag==WP+"anchor":
        v=container.find(WP+"positionV")
        if v is None and container.get("simplePos") not in {"1","true"}:
            return False
        align=v.findtext(WP+"align") if v is not None else None
        relative=v.get("relativeFrom") if v is not None else ""
        if relative in {"bottomMargin","outsideMargin"} or align in {"bottom","outside"} or (align=="center" and relative in {"page","margin"}):
            return False
        try:
            y=int(v.findtext(WP+"posOffset","0")) if v is not None else 0
            simple=container.find(WP+"simplePos")
            sy=int(simple.get("y","0")) if simple is not None and container.get("simplePos") in {"1","true"} else 0
            if y>2_500_000 or sy>2_500_000:
                return False
        except ValueError:
            return False
    ext=container.find(WP+"extent")
    try:
        if ext is None or not (0<int(ext.get("cx"))<=10_000_000 and 0<int(ext.get("cy"))<=3_000_000):
            return False
    except (ValueError,TypeError):
        return False
    return not any(n.tag in {W+"p",W+"t",W+"txbxContent"} for n in node.iter())


def _clean_picture(blob,path):
    require(0<len(blob)<=8*1024*1024,"Изображение на бланке слишком велико для безопасной переработки",409)
    try:
        with Image.open(io.BytesIO(blob)) as pic:
            require(0<pic.width*pic.height<=8_000_000 and getattr(pic,"n_frames",1)==1,
                    "Неоднозначное или многокадровое изображение в бланке",409)
            fmt=pic.format
            suffix=path.rsplit(".",1)[-1].lower()
            require((fmt=="PNG" and suffix=="png") or
                    (fmt=="JPEG" and suffix in {"jpg","jpeg"}),
                    "Формат изображения шапки не поддерживает безопасную очистку. Нужна копия PNG/JPEG.",409)
            pic=pic.convert("RGBA" if fmt=="PNG" and (pic.mode=="RGBA" or "transparency" in pic.info) else "RGB")
            result=io.BytesIO()
            pic.save(result,format=fmt,**({"quality":95,"subsampling":0} if fmt=="JPEG" else {}))
            return result.getvalue()
    except (OSError,ValueError,Image.DecompressionBombError):
        require(False,"Не удалось безопасно прочитать изображение бланка",409)


def _sensitive_core(data):
    if not data:
        return False
    root=forms.xml(data)
    for child in root:
        value=(child.text or "").strip()
        if not value:
            continue
        key=ET.QName(child).localname
        if key in {"created","modified","lastPrinted","revision"}:
            continue
        if value in {"python-docx","generated by python-docx","BIS","Черновик BIS",MARKER}:
            continue
        return True
    return False


@lru_cache(maxsize=1)
def _stock_thumbnails():
    buf=io.BytesIO()
    Document().save(buf)
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as z:
        return {z.read(n) for n in z.namelist() if n.startswith("docProps/thumbnail.")}


def redact(raw, *, trusted_derived=False):
    """Return clean template bytes and whether prior sensitive material was removed."""
    with zipfile.ZipFile(io.BytesIO(raw)) as source:
        forms.verify_passive(source)
        parts={name:source.read(name) for name in source.namelist()}
    sensitive=_sensitive_core(parts.get("docProps/core.xml"))
    if "docProps/app.xml" in parts:
        old_app=forms.xml(parts["docProps/app.xml"])
        sensitive=sensitive or any(ET.QName(n).localname in {"Company","Manager","HyperlinkBase"}
                                   and (n.text or "").strip() for n in old_app.iter())
    drop={name for name in parts if
          name.startswith(("customXml/","word/glossary/")) or
          re.match(r"word/(?:comments[^/]*|people)\.xml$",name) or
          re.match(r"docProps/(?:custom\.xml|thumbnail\.[^/]+)$",name)}
    if any(n.startswith(("word/comments","word/people","word/glossary/","docProps/custom")) for n in drop):
        sensitive=True
    # python-docx stock thumbnail is a generic file icon, not a preview of
    # prior private contents. Any other thumbnail stays private with original.
    if any(n.startswith("docProps/thumbnail.") and parts[n] not in _stock_thumbnails() for n in drop):
        sensitive=True
    # Default empty bibliography customXml is not private; any text or fields
    # in a different custom XML part make the original inappropriate to export.
    for name in drop:
        if name.startswith("customXml/") and name.endswith(".xml") and "/itemProps" not in name:
            root=forms.xml(parts[name])
            if ET.QName(root).localname!="Sources" or any(
                (n.text or "").strip() or ET.QName(n).localname=="Source" for n in root.iter()
            ):
                sensitive=True
    # Footnotes/endnotes in a form can carry old legal text. Do not silently
    # erase a potentially essential reference: a clean form is required.
    for name in ("word/footnotes.xml","word/endnotes.xml"):
        if name in parts:
            root=forms.xml(parts[name])
            require(not any((n.text or "").strip() for n in root.iter(W+"t")),
                    "Бланк содержит примечания прежнего документа. Нужна очищенная копия.",409)
    image_allowed=set()
    signature_targets=set()
    for name in list(parts):
        if not forms.PART.fullmatch(name):
            continue
        root=forms.xml(parts[name])
        relpath=_rels_path(name)
        relations=forms.xml(parts[relpath]) if relpath in parts else None
        rels={n.get("Id"):n for n in relations} if relations is not None else {}
        for node in list(root.iter(W+"commentRangeStart",W+"commentRangeEnd",W+"commentReference")):
            node.getparent().remove(node)
            sensitive=True
        for node in list(root.iter(W+"drawing",W+"pict")):
            if _signature_context(node):
                for blip in node.iter(A+"blip"):
                    relation=rels.get(blip.get(R+"embed"))
                    if relation is not None:
                        signature_targets.add(_target(name,relation.get("Target","")))
                require(not any(n.tag in {W+"p",W+"t",W+"txbxContent"} for n in node.iter()),
                        "Изображение подписи содержит текстовые поля; нужна чистая форма.",409)
                node.getparent().remove(node)
                sensitive=True
                continue
            require(_safe_logo(node,name,trusted_derived),
                    "На бланке найдено неоднозначное изображение вне безопасной шапки. Нужен чистый бланк; старое изображение не перенесено.",409)
            blips=list(node.iter(A+"blip"))
            require(len(blips)==1 and blips[0].get(R+"embed") in rels,
                    "Не удалось подтвердить источник изображения шапки",409)
            relation=rels[blips[0].get(R+"embed")]
            target=_target(name,relation.get("Target",""))
            require(target.startswith("word/media/") and target in parts,
                    "Некорректная ссылка изображения шапки",409)
            image_allowed.add(target)
        parts[name]=_xml(root)
    require(not image_allowed & signature_targets,
            "Одинаковое изображение встречается в шапке и области подписи. Нужен чистый бланк.",409)
    # Never export unused media or the detached old signature image bytes.
    for n in parts:
        if n.startswith("word/media/") and n not in image_allowed:
            drop.add(n);sensitive=True
    for n in image_allowed:
        parts[n]=_clean_picture(parts[n],n)
    # Clean generated-document metadata, not the private original.
    if "word/settings.xml" in parts:
        root=forms.xml(parts["word/settings.xml"])
        for name in ("docVars","mailMerge","rsids","trackRevisions"):
            for node in list(root.iter(W+name)):
                if name in {"docVars","mailMerge"}: sensitive=True
                node.getparent().remove(node)
        parts["word/settings.xml"]=_xml(root)
    # Remove relationships to dropped parts, including their own .rels files.
    for name in list(parts):
        if not name.endswith(".rels"):
            continue
        source=_rel_source(name)
        if source in drop:
            drop.add(name);continue
        root=forms.xml(parts[name])
        for rel in list(root):
            if _target(source,rel.get("Target","")) in drop:
                root.remove(rel)
        parts[name]=_xml(root)
    root=forms.xml(parts["[Content_Types].xml"])
    for node in list(root):
        if node.get("PartName","").lstrip("/") in drop:
            root.remove(node)
    parts["[Content_Types].xml"]=_xml(root)
    parts["docProps/core.xml"]=CORE
    parts["docProps/app.xml"]=APP
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as z:
        for name,data in parts.items():
            if name not in drop:
                z.writestr(name,data)
    with zipfile.ZipFile(io.BytesIO(out.getvalue())) as z:
        forms.verify_passive(z)
    return out.getvalue(),sensitive


def is_redacted(z):
    if "docProps/core.xml" not in z.namelist():
        return False
    root=forms.xml(z.read("docProps/core.xml"))
    return (root.findtext(DC+"description")==MARKER and
            root.findtext(DC+"creator")=="BIS" and root.findtext(DC+"title")=="Черновик BIS"
            and not _sensitive_core(z.read("docProps/core.xml")))

def verify_retained_ocr(original, cleaned, source, draft, project):
    """A static picture cannot be edited to replace an old identified party."""
    protected={"Заказчик","Адресат","Контакты","Реквизиты","Подписант","ФИО",
               "Генподрядчик","Застройщик","Технический заказчик","Подрядчик",
               "Договор","Приказ","Дата работ","Дата","Сумма","Объём"}
    with zipfile.ZipFile(io.BytesIO(original)) as z:
        originals=[n for n in z.namelist() if n.startswith("word/media/")]
    with zipfile.ZipFile(io.BytesIO(cleaned)) as z:
        retained=set(z.namelist())
    from .evidence import norm
    own=next((b["name"] for b in project["blocks"] if b["id"]==project.get("own")),"")
    for fact in source.get("facts",[]):
        match=re.match(r"Рисунок Word (\d+)",fact.get("ref",""))
        if not match or fact["key"] not in protected:
            continue
        i=int(match[1])-1
        if not 0<=i<len(originals) or originals[i] not in retained:
            continue
        key=fact["key"]; raw_value=fact.get("raw") or fact.get("value","")
        expected=(draft.get("fields",{}).get(key) or {}).get("value","")
        # Sender may be stationary branding if exactly matched to the own card.
        if key=="Генподрядчик" and own:
            expected=own
        require(expected and norm(raw_value)==norm(expected),
                "В изображении бланка есть прежнее или непроверенное значение «"+key+"». Нужна чистая шапка.",409)


# A direct stationery must provide layout, not another letter's prose. The
# derived-sample path deliberately rebuilds content and does not need this
# narrow direct-blank policy.
LETTER_LABEL=re.compile(
    r"^(?:"
    r"(?:фирменный )?бланк(?: письма| организации)?|"
    r"исходящ(?:ая корреспонденция|ее письмо|ее уведомление)|"
    r"(?:служебное )?письмо(?: заказчику)?|уведомление|запрос|"
    r"с уважением|уважаем(?:ый|ая|ые)|"
    r"(?:исх(?:одящий)?\.?|вх\.?|номер|№|дата|адресат|кому|от кого|"
    r"тема|подпись|подписант|исполнитель|контакт(?:ы)?|тел(?:ефон)?\.?|"
    r"руководитель|директор(?:у)?|генеральн(?:ый директор|ому директору)|"
    r"начальник(?:у)?|заказчик(?:у)?|генподрядчик(?:у)?|объект|договор)"
    r"\s*[:№._—–, -]*"
    r")$",
    re.I,
)
PERSON=re.compile(r"\b[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+(?:ович|евич|овна|евна)\b|"
                  r"\b[А-ЯЁ]\.\s*[А-ЯЁ]\.\s*[А-ЯЁ][а-яё-]+|"
                  r"\b[А-ЯЁ][а-яё-]+\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.",re.U)



# A direct template must not carry fixed transactional values alongside
# its genuinely variable slots. A previous outgoing number, date or amount
# is just as much prior letter content as a complete earlier paragraph.
# Keep stationery branding, registration/contact details and neutral printed
# labels; discriminate the dynamic *field* rather than reject every digit.
_DYNAMIC_LABEL = re.compile(
    r"^(?:"
    r"(?:исх(?:одящий)?|вх(?:одящий)?)\.?\s*(?:№|номер)?|"
    r"на\s*№|"
    r"(?:(?:номер|дата)\s+(?:письма|уведомления|предложения|договора|акта|приказа))|"
    r"№\s*(?:письма|уведомления|предложения|договора|акта|приказа)|"
    r"(?:номер|дата|№|кому|адресат|получатель|заказчик|подписант|подпись|"
    r"сумма(?:\s+(?:задолженности|договора|оплаты|платежа))?|стоимость|цена|"
    r"задолженность|срок(?:\s+(?:работ|выполнения|поставки|доставки|оплаты))?)"
    r")\s*[:№._–—-]*\s*$", re.I,
)
_REFERENCE = re.compile(
    r"(?:\b(?:исх(?:одящий)?|вх(?:одящий)?)\.?\s*(?:номер\s*)?№?\s*[№.:/-]*\s*\d|"
    r"\bна\s*№\s*\d|\b(?:номер|дата)\s+"
    r"(?:письма|уведомления|предложения|договора|акта|приказа)\s*[:№.-]*\s*\d|"
    r"№\s*(?:письма|уведомления|предложения|договора|акта|приказа)\s*[:№.-]*\s*\d)",
    re.I,
)
_LITERAL_DATE = re.compile(r"(?<!\d)\d{1,2}[./-]\d{1,2}[./-]\d{2,4}(?!\d)")
_LITERAL_AMOUNT = re.compile(
    r"\d(?:[\d\s.,]*\d)?\s*(?:₽|руб(?:лей|ля|ль)?\.?|тенге|KZT|RUB|USD|EUR|доллар\w*|евро)(?!\w)",
    re.I,
)
_FILLED_VALUE = re.compile(
    r"^\s*(?:кому|адресат|получатель|заказчик|подписант|подпись|сумма\w*|"
    r"стоимост\w*|цен[ауеы]|задолженност\w*|срок\w*)"
    r"(?:\s+[^:\n]{1,50})?\s*[:=]\s*(?=\S).+", re.I,
)


def _literal_previous_label(paragraph):
    """Look only at explicit adjacent physical labels, not arbitrary text."""
    prior = paragraph.getprevious()
    if prior is not None and prior.tag == W + "p":
        return content_label(forms.content(prior))
    cell = next(paragraph.iterancestors(W + "tc"), None)
    if cell is not None and next(cell.iter(W + "p"), None) is paragraph:
        previous = next(cell.itersiblings(W + "tc", preceding=True), None)
        if previous is not None:
            text = "\n".join(forms.content(p) for p in previous.findall(W + "p"))
            return content_label(text)
    return False


def content_label(text):
    return bool(not forms.SLOT.search(text) and _DYNAMIC_LABEL.fullmatch(text.strip()))


def contains_old_letter_value(paragraph, line, in_table):
    if not line or LETTER_LABEL.fullmatch(line) or _DYNAMIC_LABEL.fullmatch(line):
        return False
    if _REFERENCE.search(line) or _LITERAL_AMOUNT.search(line):
        return True
    # Dates in letter tables or a standalone date anywhere are variable.
    # A corporate registration date alongside branding in a header/footer
    # is not automatically the outgoing letter's date.
    if (_LITERAL_DATE.search(line) and in_table
            or _LITERAL_DATE.fullmatch(line.strip(" .;"))):
        return True
    if _FILLED_VALUE.match(line):
        value = line.split(":", 1)[-1] if ":" in line else line.split("=", 1)[-1]
        if re.search(r"[\w]", value):
            return True
    # A literal separated into the next cell is not made safe by splitting
    # its label and value into distinct paragraphs or table cells.
    return bool(re.search(r"[\w]", line) and _literal_previous_label(paragraph))


_TYPED_VALUE = re.compile(
    r"^\s*(?:объ[её]м\w*|количество\w*|итого|всего|сумма\w*|стоимост\w*|цен[ауеы]|"
    r"фактически\s+выполнен\w*|дата\s+(?:работ|при[её]мки|исполнения|составления)|"
    r"объект|проект|кому|адресат|получатель|заказчик|подрядчик|генподрядчик|субподрядчик|застройщик|"
    r"материал\w*|черт[её]ж\w*|работ[аы]|договор)"
    r"(?:\s+[^:\n]{1,70})?\s*[:=]\s*(?=\S).+", re.I,
)
_TYPED_LABEL = re.compile(
    r"^\s*(?:объ[её]м\w*|количество\w*|итого|всего|"
    r"сумма\w*|стоимост\w*|цен[ауеы]|дата\s+работ|объект|"
    r"проект|материал\w*|черт[её]ж\w*|работ[аы])"
    r"(?:\s+[^:\n]{1,60})?\s*[:._–—-]*$", re.I,
)
_TYPED_MEASURE = re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:м[²³]|м[23]|кг|т|шт\.?)(?!\w)", re.I,
)
_TYPED_DATE_PREFIX = re.compile(
    r"^\s*(?:дата(?:\s+(?:начала|окончания|проведения|составления|работ|при[её]мки))?|"
    r"начало\s+работ|окончание\s+работ|договор|акт\s+№)\b", re.I,
)


def _empty_compound_typed_value(original):
    """Recognise only a chain of empty markers with literal matching labels.

    Removing every marker first turns a compact clean line such as
    'Материал: {{Материал}} · партия {{Партия}}' into 'Материал: · партия'.
    Never suppress a real value before, between or after markers: intervening
    text must be punctuation or an exact known label for the *next* slot.
    """
    from .extraction import ALIASES

    parts = re.split(r"[:=]", original, maxsplit=1)
    if len(parts) != 2:
        return False
    value = parts[1]
    markers = list(forms.SLOT.finditer(value))
    if not markers or re.search(r"\w", value[:markers[0].start()]):
        return False
    for previous, marker in zip(markers, markers[1:]):
        fragment = value[previous.end():marker.start()].strip(" 	.·;,:–—-№/()")
        if not re.search(r"\w", fragment):
            continue
        target = (marker[1] or marker[2] or "").strip().lower()
        label = ALIASES.get(fragment.lower())
        if not label or ALIASES.get(target) != label:
            return False
    return not re.search(r"\w", value[markers[-1].end():])


def verify_direct_typed(raw):
    """A confirmed source is still not proof of a new act/offer's actuals.

    Avoid exporting old literal transaction values alongside new slots.
    Dedicated specimen derivation can safely reuse a filled layout; a mixed
    direct template must not silently carry those values into the new draft.
    """
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for part in z.namelist():
            if not forms.PART.fullmatch(part):
                continue
            root = forms.xml(z.read(part))
            for p in root.iter(W + "p"):
                original = forms.content(p)
                line = forms.SLOT.sub("", original).strip()
                if not line:
                    continue
                # Static column captions and normative references remain
                # valid. A numeric amount or explicitly filled transaction
                # label, however, is not an immutable part of a form.
                literal = bool(_LITERAL_AMOUNT.search(line) or _REFERENCE.search(line)
                               or _LITERAL_DATE.fullmatch(line.strip(" .;"))
                               or _TYPED_MEASURE.fullmatch(line.strip(" .;")))
                literal |= bool(_TYPED_DATE_PREFIX.search(line) and _LITERAL_DATE.search(line))
                if _TYPED_VALUE.match(line):
                    value = re.split(r"[:=]", line, maxsplit=1)[-1]
                    literal |= bool(re.search(r"[\w]", value) and not _empty_compound_typed_value(original))
                # Distinct label/value cells that contain a measurement
                # must not bypass the check by their physical separation.
                if re.search(r"\d", line):
                    prior = p.getprevious()
                    if prior is None or prior.tag != W + "p":
                        cell = next(p.iterancestors(W + "tc"), None)
                        previous = next(cell.itersiblings(W + "tc", preceding=True), None) if cell is not None else None
                        if previous is not None:
                            prior = next(previous.iter(W + "p"), None)
                    if prior is not None and not forms.SLOT.search(forms.content(prior)):
                        literal |= bool(_TYPED_LABEL.fullmatch(forms.content(prior).strip())
                                        and (_TYPED_MEASURE.search(line) or _LITERAL_DATE.search(line)
                                             or re.fullmatch(r"[\d\s.,]+", line)))
                require(not literal,
                        "В прямом бланке остались заполненные сведения прежнего документа. Нужна очищенная форма или образец для производной разметки.",
                        409)


def verify_direct_letter(raw, project):
    from .evidence import norm
    doc=Document(io.BytesIO(raw))
    own=next((b["name"] for b in project["blocks"] if b["id"]==project.get("own")),"")
    # Card label is only used to recognise fixed own branding; no legal
    # identity is invented when the label is generic or absent.
    brand=lambda s: norm(re.sub(r"^\s*(?:ООО|АО|ОАО|ПАО|ИП|ТОО)\b\s*","",s,flags=re.I).strip('«»"„ '))
    own_brand=brand(own)
    meaningful_own=bool(own_brand and own_brand not in {"генподрядчик","организация","компания"})
    for p in doc.paragraphs:
        remaining=forms.SLOT.sub("",p.text)
        for line in remaining.splitlines():
            line=" ".join(line.strip().split())
            if not line or LETTER_LABEL.fullmatch(line):
                continue
            if meaningful_own and brand(line)==own_brand:
                continue
            require(False,"На прямом бланке письма остался текст вне поля письма. Нужна пустая форма либо исходящий образец для безопасной производной разметки.",409)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for part in z.namelist():
            if not forms.PART.fullmatch(part):
                continue
            root=forms.xml(z.read(part))
            require(not any(n.tag in {W+"sdt",W+"txbxContent"} for n in root.iter()),
                    "Бланк содержит дополнительные текстовые области. Нужна очищенная форма письма.",409)
            for p in root.iter(W+"p"):
                if part=="word/document.xml" and p.getparent().tag==W+"body":
                    continue
                line=forms.SLOT.sub("",forms.content(p)).strip()
                if meaningful_own and brand(line)==own_brand:
                    continue
                require(not PERSON.search(line),
                        "На бланке сохранилось имя прежнего адресата или подписанта. Нужна очищенная форма письма.",409)
                in_table = any(a.tag == W + "tc" for a in p.iterancestors())
                require(not contains_old_letter_value(p, line, in_table and part == "word/document.xml"),
                        "На бланке остались заполненные реквизиты прежнего письма. Нужна пустая форма или исходящий образец.",409)
                if part=="word/document.xml" and in_table:
                    require(len(line)<=140 and not re.search(r"\b(?:нами выполнен|мы выполнил|сообщаем о том|настоящим уведомляем|работы завершен)\w*",line,re.I),
                            "В таблице бланка осталось содержание прежнего письма. Нужна очищенная форма.",409)
