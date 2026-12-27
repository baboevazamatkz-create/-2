"""Fresh-process account holdouts, on temporary SQLite files only."""

import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ACCOUNT_CASE = """
import os,time
from unittest.mock import patch
from fastapi.testclient import TestClient
from server import auth
from server.main import app
from server.storage import database
# Explicit synthetic fixture credentials, never a real account/password.
alpha=auth.create_account('Alpha.Owner','synthetic password for alpha fixture only')
beta=auth.create_account('Beta.Owner','synthetic password for beta fixture only')
assert alpha!=beta and alpha.startswith('acct_')
peer=('127.0.0.1',50000)
with TestClient(app,client=peer) as c:
    assert c.post('/api/session').status_code==403
    assert c.get('/api/auth/mode').json()=={'mode':'account'}
    def login(name,pw):return c.post('/api/auth/login',json={'username':name,'password':pw})
    wrong=login('alpha.owner','wrong synthetic password');unknown=login('not-a-user','wrong synthetic password');assert wrong.status_code==401 and unknown.status_code==401 and wrong.json()==unknown.json()
    a=login('ALPHA.OWNER','synthetic password for alpha fixture only').raise_for_status().json();t1=a['token'];pid=a['project']['id'];assert a['project']['docs']==[] and a['expires']>time.time()
    c.headers['Authorization']='Bearer '+t1
    assert c.post('/api/auth/register',json={'username':'new-person','password':'not real fixture password'}).status_code in (404,405)
    with database() as con: assert not con.execute('SELECT 1 FROM accounts WHERE username=?',('new-person',)).fetchone()
    org=c.post('/api/organizations',json={'name':'Фиктивная организация'}).raise_for_status().json()['id']
    assert c.get('/api/p/'+pid+'/integrations').status_code==404
    assert c.get('/mcp').status_code==403
    a2=login('alpha.owner','synthetic password for alpha fixture only').raise_for_status().json();t2=a2['token'];assert t1!=t2 and a2['project']['id']==pid
    c.headers['Authorization']='Bearer '+t2
    assert c.get('/api/organizations/'+org).status_code==200
    assert c.get('/api/p/'+pid+'/search',params={'q':'нет данных'}).status_code==200
    b=login('beta.owner','synthetic password for beta fixture only').raise_for_status().json();tb=b['token'];assert b['project']['id']!=pid
    c.headers['Authorization']='Bearer '+tb
    assert c.post('/api/role/Генподрядчик').status_code==200
    assert c.get('/api/organizations/'+org).status_code==404
    assert c.get('/api/p/'+pid+'/search',params={'q':'нет данных'}).status_code==404
    c.headers['Authorization']='Bearer '+os.environ['LEGACY_TEST_TOKEN']
    assert c.get('/api/workspace').status_code==401
    with database() as con:
        rows=con.execute('SELECT * FROM account_sessions WHERE owner=?',(alpha,)).fetchall()
        assert len(rows)==2 and {r['digest'] for r in rows}=={auth.digest(t1),auth.digest(t2)}
        pw=con.execute('SELECT salt,password_hash,kdf FROM accounts WHERE id=?',(alpha,)).fetchone()
        assert len(pw['salt'])==32 and len(pw['password_hash'])==32 and pw['kdf']==auth.KDF
        assert pw['password_hash']!=b'synthetic password for alpha fixture only'
        con.execute('UPDATE account_sessions SET created=0,expires=1 WHERE digest=?',(auth.digest(t1),))
    c.headers['Authorization']='Bearer '+t1
    assert c.get('/api/workspace').status_code==401
    c.headers['Authorization']='Bearer '+t2
    assert c.get('/api/workspace').status_code==200
    assert c.post('/api/auth/logout').status_code==200
    assert c.get('/api/workspace').status_code==401
    a3=login('alpha.owner','synthetic password for alpha fixture only').raise_for_status().json();t3=a3['token'];assert a3['project']['id']==pid
    a4=login('alpha.owner','synthetic password for alpha fixture only').raise_for_status().json();t4=a4['token'];assert a4['project']['id']==pid
    c.headers['Authorization']='Bearer '+t3
    assert c.get('/api/organizations/'+org).status_code==200
    assert c.post('/api/auth/logout-all').status_code==200
    for token in (t3,t4):
        c.headers['Authorization']='Bearer '+token
        assert c.get('/api/workspace').status_code==401
    auth.disable_account('beta.owner')
    c.headers['Authorization']='Bearer '+tb
    assert c.get('/api/workspace').status_code==401
    assert login('beta.owner','synthetic password for beta fixture only').status_code==401
    with patch.object(auth,'NAME_LIMIT',2):
        assert login('limited-fixture','wrong synthetic password').status_code==401
        assert login('limited-fixture','wrong synthetic password').status_code==401
        assert login('limited-fixture','wrong synthetic password').status_code==429
    ipclient=TestClient(app,client=('127.0.0.2',50001))
    with patch.object(auth,'PEER_LIMIT',2):
        for i,status in enumerate((401,401,429)):
            result=ipclient.post('/api/auth/login',headers={'X-Forwarded-For':f'198.51.100.{i+1}'},json={'username':f'unknown-peer-{i}','password':'synthetic invalid password'})
            assert result.status_code==status,result.text
    remote=TestClient(app,client=('203.0.113.4',50002))
    assert remote.post('/api/auth/login',headers={'X-Forwarded-For':'127.0.0.1'},json={'username':'alpha.owner','password':'synthetic password for alpha fixture only'}).status_code==403
"""


class AccountAuth(unittest.TestCase):
    def run_case(self, db, code, **env):
        proc = subprocess.run(
            [sys.executable, "-c", code],
            env={
                **os.environ,
                "STROYSVOD_DB": str(db),
                "BIS_AUTH_MODE": "account",
                "BIS_LAB": "0",
                "BIS_ACCEPTANCE": "0",
                **env,
            },
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_accounts_sessions_isolation_rate_and_legacy_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "explicit-accounts.sqlite3"
            legacy_token = "synthetic old anonymous credential"
            owner = hashlib.sha256(legacy_token.encode()).hexdigest()
            project = (
                "legacy-fixture",
                owner,
                "Старый макет",
                '{"docs":[],"blocks":[],"drafts":[],"links":[],"version":1}',
            )
            data = ("legacy-fixture", "legacy-doc", b"unchanged synthetic original")
            with closing(sqlite3.connect(db)) as con, con:
                con.executescript(
                    "CREATE TABLE owners(id TEXT PRIMARY KEY,role TEXT,active TEXT); CREATE TABLE projects(id TEXT PRIMARY KEY,owner TEXT,name TEXT,state TEXT); CREATE TABLE files(project TEXT,doc TEXT,data BLOB, PRIMARY KEY(project,doc));"
                )
                con.execute(
                    "INSERT INTO owners VALUES (?,?,?)",
                    (owner, "Генподрядчик", project[0]),
                )
                con.execute("INSERT INTO projects VALUES (?,?,?,?)", project)
                con.execute("INSERT INTO files VALUES (?,?,?)", data)
            db.chmod(0o600)
            self.run_case(db, ACCOUNT_CASE, LEGACY_TEST_TOKEN=legacy_token)
            with closing(sqlite3.connect(db)) as con, con:
                self.assertEqual(
                    con.execute(
                        "SELECT * FROM projects WHERE id=?", (project[0],)
                    ).fetchone(),
                    project,
                )
                self.assertEqual(
                    con.execute(
                        "SELECT * FROM files WHERE project=?", (project[0],)
                    ).fetchone(),
                    data,
                )
                self.assertEqual(
                    con.execute("SELECT * FROM owners WHERE id=?", (owner,)).fetchone(),
                    (owner, "Генподрядчик", project[0]),
                )
                self.assertFalse(
                    con.execute(
                        "SELECT 1 FROM accounts WHERE id=?", (owner,)
                    ).fetchone()
                )

    def test_start_without_operator_and_local_vs_demo_modes(self):
        code = """
from fastapi.testclient import TestClient
from server.main import app
try:
    with TestClient(app,client=('127.0.0.1',50000)):pass
except RuntimeError as exc:assert 'оператор' in str(exc),exc
else:raise AssertionError('No-account server unexpectedly started')
"""
        with tempfile.TemporaryDirectory() as folder:
            self.run_case(Path(folder) / "empty.sqlite3", code)
            local = """
from fastapi.testclient import TestClient
from server.main import app
c=TestClient(app,client=('127.0.0.1',50000));assert c.post('/api/session').status_code==200
assert c.post('/api/auth/login',json={'username':'a-user','password':'not a real password'}).status_code==404
r=TestClient(app,client=('203.0.113.4',50001));assert r.post('/api/session',headers={'X-Forwarded-For':'127.0.0.1'}).status_code==403
"""
            self.run_case(Path(folder) / "local.sqlite3", local, BIS_AUTH_MODE="local")
            demo = """
from fastapi.testclient import TestClient
from server.main import app
c=TestClient(app,client=('203.0.113.4',50000));r=c.post('/api/session');assert r.status_code==200,r.text
assert c.post('/api/auth/login',json={'username':'a-user','password':'not a real password'}).status_code==404
"""
            self.run_case(
                Path(folder) / "lab.sqlite3", demo, BIS_AUTH_MODE="demo", BIS_LAB="1"
            )
