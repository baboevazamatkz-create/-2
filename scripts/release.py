"""Export and check the committed tree. Never walk the runtime directory."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = {
    ".md", ".py", ".ts", ".tsx", ".css", ".svg", ".html", ".mjs", ".sh", ".ps1", ".cmd"
}
CI_WORKFLOW = ".github/workflows/acceptance.yml"
OTHER = {
    CI_WORKFLOW,
    ".gitignore",
    "package.json",
    "package-lock.json",
    "tsconfig.json",
    "requirements.txt",
    "requirements-acceptance.lock",
    "tests/fixtures/project.json",
    "tests/fixtures/materials.csv",
    "docs/evaluation/voice-terminal.png",
}
SECRET = re.compile(
    rb"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----|(?:sk-|gh[pousr]_|github_pat_|sv_mcp_)[a-zA-Z0-9_-]{20,}"
    rb"|Bearer [A-Za-z0-9_-]{24,}|https?://[^\s/@]+:[^\s/@]+@|AKIA[A-Z0-9]{16}"
    rb"|[\w-]{20,}\.[\w-]{20,}\.[\w-]{20,}"
)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def allowed_path(name):
    p = PurePosixPath(name)
    if any(part in {"dist", "node_modules", "test-results"} for part in p.parts):
        return False
    if any(part.startswith(".") for part in p.parts):
        return name in {".gitignore", CI_WORKFLOW}
    return p.suffix in SOURCE or name in OTHER or p.match("docs/evaluation/*.json")


def release(folder):
    commit = git("rev-parse", "HEAD").decode().strip()
    data = git("archive", "--format=zip", commit)
    tree = git("ls-tree", "-r", "-z", commit).rstrip(b"\0").split(b"\0")
    files = set()
    for record in tree:
        mode, path = record.split(b"\t", 1)
        name = path.decode()
        if not mode.startswith((b"100644 blob ", b"100755 blob ")) or not allowed_path(name):
            raise ValueError(name)
        files.add(name)
    with ZipFile(BytesIO(data)) as z:
        if (
            z.comment.decode() != commit
            or z.testzip()
            or files != {i.filename for i in z.infolist() if not i.is_dir()}
        ):
            raise ValueError("Состав архива не совпал с Git")
        for name in files:
            raw = z.read(name)
            if raw != git("show", commit + ":" + name):
                raise ValueError(name)
            if name.endswith(".png"):
                continue
            raw.decode("utf-8")
            if (
                SECRET.search(raw)
                or raw.startswith(b"SQLite format 3\x00")
                or b"\x00" in raw
            ):
                raise ValueError("Проверьте содержимое " + name)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / ("BIS-" + commit[:12] + ".zip")
    target.write_bytes(data)
    checksum = sha256(target.read_bytes()).hexdigest()
    target.with_suffix(".zip.sha256").write_text(f"{checksum}  {target.name}\n")
    print(commit, len(files), target, checksum)


if __name__ == "__main__":
    release(Path(sys.argv[1]).resolve())
