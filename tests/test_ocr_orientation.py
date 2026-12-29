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
    def test_standalone_layout_retry_requires_coverage_and_preserves_uncertainty(self):
        from types import SimpleNamespace
        from server.ocr_orientation import better_layout_recognition
        self.assertFalse(better_layout_recognition((99., 1., 42), (68., .56, 500)))
        self.assertTrue(better_layout_recognition((86., .9, 490), (68., .56, 500)))
        # A mixed logo/heading is misread in block mode. Auto layout yields
        # a materially better full image, not a fabricated per-word fusion.
        def output(rows):
            lines=["level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"]
            for n,(text,confidence) in enumerate(rows,1):
                for i,w in enumerate(text.split(),1):
                    lines.append(f"5\t1\t1\t1\t{n}\t{i}\t20\t20\t50\t20\t{confidence}\t{w}")
            return SimpleNamespace(stdout=("\n".join(lines)+"\n").encode())
        body="Прокат круглый. Проверка технических условий выполнена в лаборатории."
        bad=[("Непрочитанный заголовок 9471",60),(body,72)]
        good=[("Сертификат качества № M-9471",93),(body,91)]
        modes=[]
        def run(cmd,**kwargs):
            mode=cmd[cmd.index("--psm")+1];modes.append(mode)
            return output(bad if mode=="6" else good)
        image=sample_scan();raw=io.BytesIO();image.save(raw,format="JPEG")
        with patch("server.ocr_orientation.orientation_candidates",return_value=(0,)),patch("server.extraction.subprocess.run",side_effect=run):
            result=Reader().read("jpg",raw.getvalue())
        self.assertEqual(modes,["6","3"])
        self.assertTrue(result["ocr"])
        self.assertTrue(any("M-9471" in l["text"] for l in result["lines"]))
        self.assertFalse(any("Непрочитанный" in l["text"] for l in result["lines"]))
        self.assertTrue(all(f["state"]=="pending" for f in result["facts"]))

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
