"""Synthetic OCR orientation, fact provenance and low-quality coverage holdouts."""
import io
import random
import shutil
import sys
import unittest
from unittest.mock import patch
from PIL import Image, ImageDraw, ImageFont
from server.extraction import DATA, Reader


def sample_scan():
    image = Image.new("RGB", (1340, 920), "white")
    font = ImageFont.truetype("arial.ttf" if sys.platform == "win32" else "DejaVuSans.ttf", 39)
    draw = ImageDraw.Draw(image)
    for n, line in enumerate((
        "Сертификат соответствия № 672345/7",
        "Материал: Огнеупорный кирпич",
        "Поставка изготовлена в учебной мастерской",
        "Стандарт испытаний и контроль качества",
        "Проверка размеров выполнена по ведомости",
    )):
        draw.text((80, 80 + n * 102), line, font=font, fill="black")
    # Include thick rules and a table, as in typical scanned certificates.
    draw.rectangle((70, 600, 1270, 800), outline="black", width=2)
    for x in (420, 850):
        draw.line((x, 600, x, 800), fill="black", width=2)
    draw.line((70, 695, 1270, 695), fill="black", width=2)
    draw.text((95, 620), "Марка", font=font, fill="black")
    draw.text((455, 620), "Партия", font=font, fill="black")
    draw.text((885, 620), "Кол-во", font=font, fill="black")
    draw.text((95, 725), "ШЛ-1", font=font, fill="black")
    draw.text((455, 725), "1237", font=font, fill="black")
    draw.text((885, 725), "113", font=font, fill="black")
    return image


def image_pdf(image):
    out = io.BytesIO()
    image.save(out, format="PDF", resolution=160)
    return out.getvalue()


@unittest.skipUnless(shutil.which("tesseract") and (DATA / "rus.traineddata").exists(), "local Russian OCR required")
class OCRRotationHoldout(unittest.TestCase):
    def assert_scan(self, pdf, max_calls):
        reader = Reader()
        result = reader.read("pdf", pdf)
        self.assertTrue(result["ocr"])
        self.assertEqual(result["pdf_coverage"]["incomplete"], [])
        fact = next(f for f in result["facts"] if f["key"] == "Сертификат")
        self.assertEqual(fact["value"], "672345/7")
        self.assertEqual(fact["state"], "pending")
        line = next(l for l in result["lines"] if l["ref"] == fact["ref"])
        self.assertIn("672345/7", line["text"])
        self.assertIn("Огнеупорный кирпич", "\n".join(l["text"] for l in result["lines"]))
        self.assertLessEqual(reader.ocr_calls, max_calls)

    def test_four_physical_orientations(self):
        image = sample_scan()
        for angle, limit in ((0, 1), (90, 1), (-90, 2), (180, 2)):
            with self.subTest(angle=angle):
                self.assert_scan(image_pdf(image.rotate(angle, expand=True)), limit)

    def test_pdf_rotate_metadata_does_not_double_rotate(self):
        import pypdfium2 as pdf
        doc = pdf.PdfDocument(image_pdf(sample_scan().rotate(90, expand=True)))
        doc[0].set_rotation(90)
        out = io.BytesIO()
        doc.save(out)
        self.assert_scan(out.getvalue(), 1)

    def test_blank_or_noisy_page_cannot_claim_complete_read(self):
        image = Image.new("RGB", (1000, 900), "white")
        rng = random.Random(71)
        draw = ImageDraw.Draw(image)
        for _ in range(300):
            x, y = rng.randrange(970), rng.randrange(870)
            draw.line((x, y, x + rng.randrange(4, 24), y + rng.randrange(4, 24)), fill="black", width=1)
        result = Reader().read("pdf", image_pdf(image))
        self.assertEqual(result["pdf_coverage"]["incomplete"], [1])
        self.assertFalse(result["facts"])
        self.assertTrue(any("низкая уверенность OCR" in w for w in result["warnings"]))

    def test_gibberish_even_with_plausible_pair_is_not_a_fact(self):
        # TSV from a bad OCR run can coincidentally resemble a typed source.
        from subprocess import CompletedProcess
        tsv = "header\n5\t1\t1\t1\t1\t1\t0\t0\t1\t1\t12\tЗаказчик:\n5\t1\t1\t1\t1\t2\t0\t0\t1\t1\t14\tПодмена\n"
        reader = Reader()
        with patch("server.extraction.subprocess.run", return_value=CompletedProcess([], 0, tsv.encode(), b"")):
            result = reader.read("pdf", image_pdf(sample_scan()))
        self.assertEqual(result["pdf_coverage"]["incomplete"], [1])
        self.assertEqual(len(result["lines"]), 1)
        self.assertEqual(result["facts"], [])
        self.assertEqual(result["uncertain"], [result["lines"][0]["ref"]])
        self.assertLessEqual(reader.ocr_calls, 3)


if __name__ == "__main__":
    unittest.main()
