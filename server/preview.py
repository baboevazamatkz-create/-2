"""Optional local pagination of already verified passive Word drafts."""

import base64
import io
import os
import shutil
import subprocess
import tempfile
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from zipfile import ZipFile

from .forms import verify_passive
from .projects import require

office = shutil.which("soffice") or shutil.which("libreoffice")
if not office and os.name == "nt":
    location = (
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "LibreOffice/program/soffice.com"
    )
    if location.is_file():
        office = str(location)
if os.environ.get("BIS_WINDOWS_PILOT") == "1" and os.environ.get("BIS_AUTH_MODE") == "account":
    office = None  # No LibreOffice process in the less-isolated Windows account pilot.
_guard = Lock()
_cache = OrderedDict()


def convert(data):
    require(
        not (os.environ.get("BIS_WINDOWS_PILOT") == "1" and os.environ.get("BIS_AUTH_MODE") == "account"),
        "В учебном Windows-пилоте откройте скачанный черновик в Word. Изолированный предпросмотр недоступен.",
        503,
    )
    require(office, "Для просмотра листов установите LibreOffice на сервере.", 503)
    with ZipFile(io.BytesIO(data)) as doc:
        verify_passive(doc)
    with tempfile.TemporaryDirectory(prefix="bis-") as work:
        root = Path(work)
        profile = root / "profile"
        (profile / "user").mkdir(parents=True)
        (profile / "user/registrymodifications.xcu").write_text(
            '<?xml version="1.0" encoding="UTF-8"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
            '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item></oor:items>',
            encoding="utf-8",
        )
        path = root / "draft.docx"
        path.write_bytes(data)
        env = {
            k: v
            for k, v in os.environ.items()
            if k
            in (
                "PATH",
                "SystemRoot",
                "SYSTEMROOT",
                "WINDIR",
                "LANG",
                "LC_ALL",
                "FONTCONFIG_FILE",
                "LD_LIBRARY_PATH",
            )
        }
        env.update(HOME=work, TEMP=work, TMP=work, TMPDIR=work, XDG_CACHE_HOME=work)
        try:
            proc = subprocess.run(
                [
                    office,
                    "-env:UserInstallation=" + profile.as_uri(),
                    "--headless",
                    "--norestore",
                    "--nodefault",
                    "--nolockcheck",
                    "--convert-to",
                    "pdf:writer_pdf_Export",
                    "--outdir",
                    work,
                    str(path),
                ],
                cwd=root,
                env=env,
                timeout=35,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            )
        except (subprocess.TimeoutExpired, OSError):
            require(False, "Предпросмотр недоступен. Сверьте документ в Word.", 503)
        pdf = root / "draft.pdf"
        require(
            proc.returncode == 0
            and pdf.is_file()
            and 0 < pdf.stat().st_size <= 24 * 1024 * 1024,
            "Не удалось отобразить листы. Сверьте черновик в Word.",
            422,
        )
        return pdf.read_bytes()


def page(pid, digest, data, number):
    # PDFium is not thread-safe. Authorisation and the live hash check precede
    # this cache lookup on every request, including subsequent pages.
    import pypdfium2 as pdf

    with _guard:
        key = (pid, digest)
        if key not in _cache:
            _cache[key] = convert(data)
            while len(_cache) > 3:
                _cache.popitem(last=False)
        _cache.move_to_end(key)
        with pdf.PdfDocument(_cache[key]) as doc:
            count = len(doc)
            require(
                1 <= number <= count <= 100, "Проверьте номер и количество листов", 422
            )
            sheet = doc[number - 1]
            scale = min(2.0, 1900 / max(sheet.get_size()))
            bitmap = sheet.render(scale=scale)
            try:
                result = io.BytesIO()
                bitmap.to_pil().save(result, format="PNG")
            finally:
                bitmap.close()
                sheet.close()
        return dict(
            sha256=digest,
            page=number,
            count=count,
            image=base64.b64encode(result.getvalue()).decode("ascii"),
        )
