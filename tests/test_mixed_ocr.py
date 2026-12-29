"""A synthetic PDF has a native header and raster Russian body on the same page."""
import io
import shutil
import sys
import unittest
from PIL import Image, ImageDraw, ImageFont
from server.extraction import Reader, DATA, extract


def mixed_pdf(placement="500 0 0 230 50 350", *, header_over_image=False):
    image = Image.new("RGB", (1100, 500), "white")
    font = ImageFont.truetype("arial.ttf" if sys.platform == "win32" else "DejaVuSans.ttf", 45)
    draw = ImageDraw.Draw(image)
    draw.text((50, 60), "Заказчик: Учебный завод", font=font, fill="black")
    draw.text((50, 180), "Договор: ТЕСТ-27", font=font, fill="black")
    jpg = io.BytesIO()
    image.save(jpg, format="JPEG", quality=95)
    picture = jpg.getvalue()
    native = b"BT /F1 16 Tf 50 740 Td (Synthetic reference header) Tj ET"
    raster = f"q {placement} cm /Im1 Do Q".encode("ascii")
    stream = raster + b"\n" + native if header_over_image else native + b"\n" + raster
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> /XObject << /Im1 5 0 R >> >> /Contents 6 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /XObject /Subtype /Image /Width 1100 /Height 500 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length " + str(len(picture)).encode() + b" >>\nstream\n" + picture + b"\nendstream",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for n, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out.extend(f"{n} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        out.extend(f"{offset:010} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Root 1 0 R /Size {len(offsets)} >>\nstartxref\n{xref}\n%%EOF".encode())
    return bytes(out)


@unittest.skipUnless(shutil.which("tesseract") and (DATA / "rus.traineddata").exists(), "local Russian OCR required")
class MixedOCR(unittest.TestCase):
    def test_native_header_and_raster_body(self):
        result = extract("mixed.pdf", mixed_pdf())
        self.assertTrue(result["ocr"])
        self.assertEqual(sum("Synthetic reference header" in l["text"] for l in result["lines"]), 1)
        target = next(f for f in result["facts"] if f["key"] == "Заказчик")
        self.assertEqual(target["value"], "Учебный завод")
        self.assertRegex(target["ref"], r"^Стр\. 1 · \d+$")
        self.assertEqual(target["state"], "pending")
        self.assertEqual(len({l["ref"] for l in result["lines"]}), len(result["lines"]))
        self.assertTrue(any("смешанная страница" in w for w in result["warnings"]))

    def test_small_readable_raster_region_below_old_area_threshold(self):
        # 220 x 100 pt is 4.5% of a letter-size sheet. The old 8% gate
        # dropped an entire short scanned record while claiming complete PDF.
        result = extract("small-mixed.pdf", mixed_pdf("220 0 0 100 50 350"))
        self.assertTrue(result["ocr"])
        party = next(f for f in result["facts"] if f["key"] == "Заказчик")
        self.assertEqual(party["value"], "Учебный завод")
        self.assertIn(party["ref"], {line["ref"] for line in result["lines"]})
        self.assertEqual(result["pdf_coverage"]["incomplete"], [])

    def test_overlap_and_too_small_text_regions_are_reported_incomplete(self):
        for content in (
            mixed_pdf("500 0 0 230 40 520", header_over_image=True),
            mixed_pdf("50 0 0 15 50 350"),
        ):
            # Single reader, no expensive retry; visible native text preserved,
            # but a skipped raster region must not count as complete coverage.
            result = Reader().read("pdf", content)
            self.assertTrue(any("Synthetic reference header" in l["text"] for l in result["lines"]))
            self.assertEqual(result["pdf_coverage"]["incomplete"], [1])
            self.assertTrue(any("графика не прочитана" in w for w in result["warnings"]))
            self.assertFalse(any(f["key"] == "Заказчик" for f in result["facts"]))

    def test_api_upload_preserves_source(self):
        from test_shared_library import session, project, upload
        client = session()
        path = project(client, "Проверка смешанного скана")
        content = mixed_pdf()
        doc = upload(client, path, "mixed.pdf", content, "project", "site", "other", confirm=False)
        self.assertTrue(doc["ocr"])
        self.assertEqual(doc["status"], "review")
        target = next(f for f in doc["facts"] if f["key"] == "Заказчик")
        self.assertEqual(target["value"], "Учебный завод")
        self.assertEqual(target["state"], "pending")
        self.assertEqual(client.get(path + "/docs/" + doc["id"] + "/file").raise_for_status().content, content)
        self.assertTrue(client.get(path + "/docs/" + doc["id"] + "/scan/1").raise_for_status().content.startswith(b"\x89PNG"))

    def test_budget_visible(self):
        reader = Reader()
        reader.ocr_calls = 12
        self.assertEqual(reader.image(Image.new("RGB", (30, 30), "white"), "Стр. 8"), 0)
        self.assertTrue(any("Стр. 8" in w and "не выполнено OCR" in w for w in reader.warnings))


if __name__ == "__main__":
    unittest.main()
