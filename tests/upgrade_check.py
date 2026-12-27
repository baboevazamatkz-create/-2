"""Test actual releases with separate interpreters, never an installed DB."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "e26a9b643ff841131c2e23e763b835e11c8a7c9f"
PREFIX = """
from fastapi.testclient import TestClient
from server.main import app
from pathlib import Path
from hashlib import sha256
from server.storage import database
import json
c=TestClient(app, client=("127.0.0.1", 50000))
ref=Path('fixture.json')
if not ref.exists():
    w=c.post("/api/session").raise_for_status().json()
    ref.write_text(json.dumps(dict(token=w["token"],project=w["project"]["id"],doc=w["project"]["docs"][0]["id"])))
f=json.loads(ref.read_text())
c.headers["Authorization"]="Bearer "+f["token"]
path="/api/p/"+f["project"]
def blob():return sha256(c.get(path+"/docs/"+f["doc"]+"/file").raise_for_status().content).hexdigest()
def state():return c.get('/api/workspace').raise_for_status().json()['project']
"""
CREATE = """
assert 'kinds' not in c.get('/api/workspace').json()
f['hash']=blob()
f['draft']=c.post(path+'/orders',json=dict(type="act",query="Опора 7")).raise_for_status().json()['project']['drafts'][0]['id']
ref.write_text(json.dumps(f))
assert "12.05.2026" in state()['drafts'][0]['body']
"""
UPGRADE = """
with database() as db:
    assert {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")} >= {"model_calls","model_limits","artifacts","local_index","local_vectors"}
assert blob()==f['hash'] and f['draft']==state()['drafts'][0]['id']
assert "12.05.2026" in state()['drafts'][0]['body']
c.post(path+'/command',json={'task':f['draft'],'query':'Повтори сборку'}).raise_for_status()
assert c.get(path+'/orders/'+f['draft']+'/word').raise_for_status().content.startswith(b'PK')
c.post(path+'/command',json={'query':'Подготовь АОСР на облицовку'}).raise_for_status()
assert state()['drafts'][0]['stage']=='review'
"""
RESUME = """
assert state()['activeTask']==state()['drafts'][0]['id']
r=c.post(path+'/command',json={'query':'Сделай из того, что есть'}).raise_for_status().json()
d=r['project']['drafts'][0]
assert d['stage']=='verified' and d['type']=='aosr'
f['sha']=d['artifact']['sha256']
ref.write_text(json.dumps(f))
"""
GET = """
r=c.post(path+'/command',json={'query':'Пришли файл'}).raise_for_status().json()
data=c.get(path+'/orders/'+r['result']['draft']+'/word').raise_for_status().content
assert f['sha']==sha256(data).hexdigest()
assert len(state()['drafts'])==2 and f['hash']==blob()
with database() as db:assert db.execute("pragma integrity_check").fetchone()[0]=='ok'
"""
ROLLBACK = """
assert len(state()['drafts'])==1 and state()['drafts'][0]['id']==f['draft']
assert f['hash']==blob()
with database() as db:assert not db.execute("SELECT 1 FROM sqlite_master WHERE name IN ('artifacts','model_calls','model_limits','local_index','local_vectors')").fetchone()
"""


def main():
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        old = base / "release.zip"
        old.write_bytes(
            subprocess.check_output(
                ["git", "archive", "--format=zip", BASELINE, "server"], cwd=ROOT
            )
        )
        db = base / "lab.sqlite"
        safe = base / "safe.sqlite"

        def run(root, dbpath, probe):
            env = {**os.environ, "PYTHONPATH": str(root), "STROYSVOD_DB": str(dbpath)}
            subprocess.run(
                [sys.executable, "-c", PREFIX + probe], env=env, cwd=base, check=True
            )

        run(old, db, CREATE)
        subprocess.run(
            [sys.executable, str(ROOT / "scripts/backup.py"), str(db), str(safe)],
            check=True,
        )
        run(ROOT, db, UPGRADE)
        run(ROOT, db, RESUME)
        run(ROOT, db, GET)
        run(old, safe, ROLLBACK)
        print(
            "Чистая старая схема, копия, обновление, два перезапуска и откат проверены"
        )


if __name__ == "__main__":
    main()
