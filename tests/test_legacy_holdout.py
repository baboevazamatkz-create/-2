"""Legacy Word main-story controls: no Office process or real files required."""
import io
import struct
import unittest
from unittest.mock import patch
from server.extraction import Reader
from server import legacy


def streams(pieces, main_length=None, *, invalid_fc=None):
    """Minimal MS-DOC FIB + CLX streams for testing piece-table validation."""
    word = bytearray(512)
    word[:2] = b"\xec\xa5"
    struct.pack_into("<H", word, 2, 0xc1)
    cp = [0]
    pcd = []
    for raw, compressed in pieces:
        pos = len(word)
        fc = (pos * 2 | 0x40000000) if compressed else pos
        if invalid_fc is not None:
            fc |= invalid_fc
        pcd.append(struct.pack("<HIH", 0, fc, 0))
        word.extend(raw)
        cp.append(cp[-1] + len(raw) // (1 if compressed else 2))
    piece_table = struct.pack(f"<{len(cp)}I", *cp) + b"".join(pcd)
    table = b"\x02" + struct.pack("<I", len(piece_table)) + piece_table
    struct.pack_into("<I", word, 76, cp[-1] if main_length is None else main_length)
    struct.pack_into("<II", word, 418, 0, len(table))
    return {"WordDocument": bytes(word), "0Table": table}


class OLE:
    def __init__(self, data, paths=()):
        self.data, self.paths = data, paths

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def listdir(self):
        return [list(path) for path in self.paths]

    def openstream(self, name):
        return io.BytesIO(self.data[name])


class LegacyHoldout(unittest.TestCase):
    def read_story(self, text):
        raw = text.encode("utf-16-le")
        with patch.object(legacy.olefile, "OleFileIO", return_value=OLE(streams([(raw, False)]))):
            return Reader().read("doc", b"synthetic")

    def test_fields_spanning_fragments_and_nested_fields_excluded(self):
        result = self.read_story(
            "Договор: К-781\r"
            "Префикс\x13 HYPERLINK внутренний адрес\r"
            "Заказчик: Ложная организация\r"
            "\x13 MERGEFIELD скрытая переменная\x14Скрытый результат\x15\x14\r"
            "Сумма: 9000000 руб.\r"
            "\x15хвост\r"
            "Аванс: 12 %\r"
        )
        self.assertEqual([f["value"] for f in result["facts"]], ["К-781", "12 %"])
        refs = [line["ref"] for line in result["lines"]]
        self.assertEqual(refs, ["DOC · фрагмент 1", "DOC · фрагмент 7"])
        self.assertEqual(result["uncertain"], refs)
        self.assertTrue(any("не включены в поиск" in w for w in result["warnings"]))
        self.assertTrue(any("прочитан частично" in w for w in result["warnings"]))

    def test_malformed_field_separator_and_open_range_fail_closed(self):
        for source in (
            "Договор: К-781\r\x14\rЗаказчик: Ложный\r",
            "Договор: К-781\r\x13\rЗаказчик: Ложный\r",
        ):
            result = self.read_story(source)
            self.assertEqual([f["value"] for f in result["facts"]], ["К-781"])
            self.assertEqual(len(result["lines"]), 1)
            self.assertTrue(result["warnings"])

    def test_cell_mark_and_embedded_object_do_not_generate_typed_claims(self):
        result = self.read_story(
            "Договор: К-781\r"
            "Заказчик: Исторический пример\r\x07"
            "Сумма: 9000000 руб.\x07\r"
            "Поставщик: Учебный\x01 объект\r"
            "Аванс: 12 %\r"
        )
        # Preserve these fragments for cautious search, not typed extraction.
        self.assertIn("Заказчик: Исторический пример", [l["text"] for l in result["lines"]])
        self.assertIn("Сумма: 9000000 руб.", [l["text"] for l in result["lines"]])
        self.assertEqual([f["value"] for f in result["facts"]], ["К-781", "12 %"])
        self.assertEqual(set(result["uncertain"]), {l["ref"] for l in result["lines"]})

    def test_piece_boundary_and_main_story_limit(self):
        data = streams([(b"Prefix ", True), ("Договор: К-781\rСкрытая сноска".encode("utf-16-le"), False)],
                       main_length=len("Prefix Договор: К-781\r"))
        with patch.object(legacy.olefile, "OleFileIO", return_value=OLE(data)):
            self.assertEqual(legacy.body(b"synthetic"), "Prefix Договор: К-781\r")

    def test_invalid_compressed_pieces_are_never_guessed(self):
        for data in (
            streams([("Договор".encode("cp1251"), True)]),
            streams([(b"Contract", True)], invalid_fc=1),
            streams([(b"Contract", True)], invalid_fc=0x80000000),
        ):
            with patch.object(legacy.olefile, "OleFileIO", return_value=OLE(data)):
                with self.assertRaises(ValueError):
                    Reader().read("doc", b"synthetic")

    def test_active_attachment_rejected_before_stream_read(self):
        with patch.object(legacy.olefile, "OleFileIO", return_value=OLE({}, [("ObjectPool", "Document")])):
            with self.assertRaises(ValueError):
                Reader().read("doc", b"synthetic")


if __name__ == "__main__":
    unittest.main()
