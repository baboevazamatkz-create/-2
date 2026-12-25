"""Read the main text story of an unencrypted Word 97–2003 file without running Office."""

import io
import re
import struct

import olefile


def body(data):
    error = "Не удалось разобрать DOC. Сохраните копию в DOCX и проверьте оригинал."
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        if any(
            component.casefold() in {"macros", "vba", "_vba_project", "objectpool"}
            for path in ole.listdir()
            for component in path
        ):
            raise ValueError(
                "DOC с макросами или активными вложениями не поддерживается."
            )
        word = ole.openstream("WordDocument").read()
        if (
            len(word) < 426
            or word[:2] != b"\xec\xa5"
            or struct.unpack_from("<H", word, 2)[0] < 0x00C1
        ):
            raise ValueError(error)
        flags = struct.unpack_from("<H", word, 10)[0]
        if flags & 0x8100:
            raise ValueError("Зашифрованный DOC не поддерживается.")
        table = ole.openstream("1Table" if flags & 0x200 else "0Table").read()
    # MS-DOC FibRgLw97.ccpText and FibRgFcLcb97.fcClx. Later stories
    # (footnotes, headers, changes) cannot become facts of the main story.
    length = struct.unpack_from("<I", word, 76)[0]
    offset, size = struct.unpack_from("<II", word, 418)
    if length > 150000 or offset + size > len(table):
        raise ValueError(error)
    clx = table[offset : offset + size]
    pos = 0
    while pos + 3 <= len(clx) and clx[pos] == 1:
        pos += 3 + struct.unpack_from("<H", clx, pos + 1)[0]
    if pos + 5 > len(clx) or clx[pos] != 2:
        raise ValueError(error)
    size = struct.unpack_from("<I", clx, pos + 1)[0]
    pieces = clx[pos + 5 : pos + 5 + size]
    count = (size - 4) // 12
    if len(pieces) != size or (size - 4) % 12 or not 1 <= count <= 20000:
        raise ValueError(error)
    cp = struct.unpack_from(f"<{count + 1}I", pieces)
    if cp[0] != 0 or cp[-1] < length or cp[-1] > 1000000:
        raise ValueError(error)
    paragraphs = []
    for n in range(count):
        start, end = cp[n : n + 2]
        if end < start or end > cp[-1]:
            raise ValueError(error)
        if start >= length:
            continue
        fc = struct.unpack_from("<I", pieces, 4 * (count + 1) + 8 * n + 2)[0]
        compressed = bool(fc & 0x40000000)
        addr = (fc & 0x3FFFFFFF) // (2 if compressed else 1)
        stop = addr + (min(end, length) - start) * (1 if compressed else 2)
        if stop > len(word) or addr < 426:
            raise ValueError(error)
        # Avoid assuming a national code page for an ambiguous compressed run.
        paragraphs.append(
            word[addr:stop].decode("ascii" if compressed else "utf-16-le")
        )
    return "".join(paragraphs)


def read_into(reader, data):
    try:
        source = body(data)
    except (OSError, struct.error, UnicodeError, IndexError) as exc:
        raise ValueError("Текст DOC недоступен. Сохраните копию в DOCX.") from exc
    reader.warnings.add(
        "Старый DOC прочитан частично. Сверьте таблицы, колонтитулы, правки, сноски и рисунки с оригиналом."
    )
    for n, text in enumerate(re.split(r"[\r\x07\x0b\x0c]", source), 1):
        # Never treat an Office field code as a verified value.
        reader.line(
            f"DOC · фрагмент {n}",
            re.sub(r"[\x00-\x1f]", " ", text),
            extract_pairs=not re.search(r"[\x13-\x15]", text),
        )
