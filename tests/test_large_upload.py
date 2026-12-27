"""Real PDF with an uncompressed scan attachment, not bytes padded around a fake PDF."""
import os
import tempfile
import unittest
from hashlib import sha256
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile
from pathlib import Path

from fastapi.testclient import TestClient

from server.extraction import MAX_BYTES

tmp = tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"] = str(Path(tmp.name) / "large.sqlite3")
from server.main import app


def large_contract_pdf():
    # Valid PDF text with a defined ToUnicode map and a real 15 MiB RGB image.
    # Uncompressed image streams occur in engineering PDF exports and scans.
    label = "Договор: ГП-047"
    unique = sorted(set(label))
    codes = {letter: (65 + i) for i, letter in enumerate(unique)}
    mapping = "\n".join(
        f"<{code:02x}> <{ord(letter):04x}>" for letter, code in codes.items()
    )
    cmap = (
        "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Synthetic-UCS def\n/CMapType 2 def\n"
        "1 begincodespacerange\n<00> <ff>\nendcodespacerange\n"
        f"{len(codes)} beginbfchar\n{mapping}\nendbfchar\n"
        "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
    ).encode("ascii")

    def stream(data, attrs=b""):
        return b"<< /Length " + str(len(data)).encode() + b" " + attrs + b" >>\nstream\n" + data + b"\nendstream"

    text = bytes(codes[x] for x in label)
    content = b"BT /F1 14 Tf 72 720 Td (" + text + b") Tj ET\nq 400 0 0 500 72 150 cm /Im1 Do Q"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> /XObject << /Im1 6 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 7 0 R >>",
        stream(content),
        stream(b"\xe8\xe8\xe8" * (2500 * 2100), b"/Type /XObject /Subtype /Image /Width 2500 /Height 2100 /ColorSpace /DeviceRGB /BitsPerComponent 8"),
        stream(cmap),
    ]
    result = bytearray(b"%PDF-1.4\n%\xff\xff\xff\xff\n")
    positions = [0]
    for i, obj in enumerate(objects, 1):
        positions.append(len(result))
        result.extend(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    start = len(result)
    result.extend(f"xref\n0 {len(positions)}\n0000000000 65535 f \n".encode())
    for pos in positions[1:]:
        result.extend(f"{pos:010d} 00000 n \n".encode())
    result.extend(f"trailer\n<< /Size {len(positions)} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())
    return bytes(result)


class LargeUpload(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app, client=("127.0.0.1", 50000))
        session = self.c.post("/api/session").raise_for_status().json()
        self.c.headers["Authorization"] = "Bearer " + session["token"]
        self.url = "/api/p/" + session["project"]["id"]

    def test_upload_contract_larger_than_13_mib(self):
        data = large_contract_pdf()
        self.assertGreater(len(data), 13 * 1024 * 1024)
        response = self.c.post(self.url + "/upload", files={"file": ("договор.pdf", data)})
        self.assertEqual(response.status_code, 200, response.text[:300])
        key = response.json()["uploaded"]
        url = self.url + "/docs/" + key
        doc = self.c.get(url).raise_for_status().json()
        self.assertIn(("Договор", "ГП-047"), [(f["key"], f["value"]) for f in doc["facts"]])
        reviewed = self.c.post(url + "/review", json={
            "version": doc["revision"], "status": "confirmed",
            "facts": [dict(key=f["key"], ref=f["ref"], value=f["value"], state="confirmed") for f in doc["facts"]]
        }).raise_for_status()
        self.assertEqual(reviewed.status_code, 200)
        self.assertEqual(sha256(self.c.get(url + "/file").raise_for_status().content).digest(), sha256(data).digest())

    def test_request_limits_remain_bounded(self):
        # Verify the HTTP middleware rejects before parsing a too-large upload.
        response = self.c.post(self.url + "/upload", content=b"x", headers={"Content-Length": str(MAX_BYTES + 65537)})
        self.assertEqual(response.status_code, 413)
        self.assertIn("50 МБ", response.json()["detail"])
        response = self.c.post(self.url + "/orders", content=b"x", headers={"Content-Length": str(13 * 1024 * 1024)})
        self.assertEqual(response.status_code, 413)

    def test_actual_oversize_file_and_office_expansion_rejected(self):
        # Multipart overhead fits in the request guard; the exact file cap
        # must still reject an oversized payload before extraction or storage.
        response = self.c.post(self.url + "/upload", files={"file": ("large.pdf", b"x" * (MAX_BYTES + 1))})
        self.assertEqual(response.status_code, 413)
        self.assertIn("50 МБ", response.json()["detail"])
        # A highly compressed Office ZIP still cannot inflate past 60 MB.
        data = BytesIO()
        with ZipFile(data, "w", compression=ZIP_DEFLATED) as archive:
            with archive.open("word/document.xml", "w") as dest:
                for _ in range(60):
                    dest.write(b" " * 1024 * 1024)
        response = self.c.post(self.url + "/upload", files={"file": ("bomb.docx", data.getvalue())})
        self.assertEqual(response.status_code, 400)
        self.assertIn("распакованный", response.json()["detail"])
