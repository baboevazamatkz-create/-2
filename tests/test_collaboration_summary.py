"""Metadata-only collaboration has no route to native project documents."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CASE = """
from fastapi.testclient import TestClient
from server import auth
from server.main import app
from server.storage import database
for name in ('owner.demo','member.demo','other.demo'):
    auth.create_account(name,'synthetic fixture password '+name)
peer=('127.0.0.1',50000)
def login(name):
    c=TestClient(app,client=peer);r=c.post('/api/auth/login',json={'username':name,'password':'synthetic fixture password '+name}).raise_for_status().json();c.headers['Authorization']='Bearer '+r['token'];return c,r['project']['id']
owner,_=login('owner.demo');member,member_project=login('member.demo');outsider,_=login('other.demo')
assert member.get('/api/collaboration/projects').json()==[]
org=owner.post('/api/organizations',json={'name':'Фиктивная организация'}).raise_for_status().json()['id']
project=owner.post('/api/projects?own=company',json={'project':{'name':'Закрытый макет'},'blocks':[{'id':'company','type':'organization','kind':'Генподрядчик','name':'Фиктивная организация'},{'id':'unbound','type':'organization','kind':'Заказчик','name':'Фиктивная организация'},{'id':'site','type':'object','name':'Объект'}]}).raise_for_status().json()['project'];pid=project['id'];base='/api/p/'+pid

def version():return owner.post(base+'/activate').raise_for_status().json()['project']['version']
def bind():owner.post(base+'/organization-bindings/company',json={'organization':org,'role':'Генподрядчик','version':version()}).raise_for_status()
bind()
raw=b'SYNTHETIC-PRIVATE-DOCUMENT'
doc=owner.post(base+'/upload',files={'file':('test.txt',raw)},params={'scope':'project','block':'site'}).raise_for_status().json()['uploaded']
drafts=owner.post(base+'/orders',json={'type':'aosr','query':'Составь АОСР','partial':True}).raise_for_status().json()['project']['drafts'];task=drafts[0]['id']

def code(client=member):return client.post('/api/collaboration/code').raise_for_status().json()['code']
def invite(value,block='company',capability='viewer_summary'):
    return owner.post(base+'/collaboration',json={'code':value,'block':block,'version':version(),'capability':capability})
def accept(value):return member.post('/api/collaboration/invitations/'+value+'/accept')
def summary():return member.get('/api/collaboration/projects/'+pid)
def inbox():return member.get('/api/collaboration/invitations').raise_for_status().json()

c=code();assert invite(c,block='unbound').status_code==409
assert invite(c,capability='editor').status_code==422
assert invite('bis_invite_invalid').status_code==404
assert invite(code(owner)).status_code==404
r=invite(c).raise_for_status().json();key=r['id'];assert r['state']=='pending' and r['recipient']=='member.demo' and r['construction_role']=='Генподрядчик';assert invite(c).status_code==404
with database() as con:
    row=con.execute('SELECT digest,consumed FROM collaboration_codes WHERE digest=?',(auth.digest(c),)).fetchone();assert row['digest']!=c and row['consumed'] is not None
assert [i['id'] for i in inbox()]==[key]
assert outsider.get('/api/collaboration/invitations').json()==[]
assert outsider.get('/api/collaboration/projects').json()==[]
assert outsider.post('/api/collaboration/invitations/'+key+'/accept').status_code==404
assert summary().status_code==404
assert member.get(base+'/search',params={'q':'SYNTHETIC-PRIVATE-DOCUMENT'}).status_code==404
assert accept(key).raise_for_status().json()['state']=='accepted';assert inbox()==[]
s=summary().raise_for_status().json();assert s['project']==pid and s['projectName']=='Закрытый макет' and s['organizationName']=='Фиктивная организация' and s['capability']=='viewer_summary'
assert set(s)=={'id','project','projectName','organizationName','constructionRole','capability','state','expires','accepted'},s
assert member.get('/api/collaboration/projects').json()==[s]
assert outsider.get('/api/collaboration/projects/'+pid).status_code==404
for path in ('/docs/'+doc,'/docs/'+doc+'/file','/search?q=PRIVATE','/index','/shared-sources','/organization-bindings','/collaboration','/orders/'+task+'/word','/orders/'+task+'/package','/specification'):
    denied=member.get(base+path);assert denied.status_code==404,(path,denied.status_code,denied.text)
for path,body in (('/activate',None),('/command',{'query':'Документы'}),('/blocks',{'id':'site','name':'Подмена','type':'object','kind':'','x':0,'y':0})):
    denied=member.post(base+path,json=body) if body is not None else member.post(base+path);assert denied.status_code==404,(path,denied.status_code)
assert member.get('/api/organizations/'+org).status_code==404
assert member.post('/api/role/Генподрядчик').status_code==200
assert member.get('/api/workspace').json()['project']['id']==member_project
assert member.get(base+'/docs/'+doc+'/file').status_code==404
assert owner.get(base+'/docs/'+doc+'/file').content==raw
owner.delete(base+'/collaboration/'+key).raise_for_status();assert summary().status_code==404 and member.get('/api/collaboration/projects').json()==[]
key=invite(code()).raise_for_status().json()['id'];accept(key).raise_for_status();owner.delete(base+'/organization-bindings/company',params={'version':version()}).raise_for_status();assert summary().status_code==404;bind();assert summary().status_code==404
c=code()
with database() as con:con.execute('UPDATE collaboration_codes SET created=0,expires=1 WHERE digest=?',(auth.digest(c),))
assert invite(c).status_code==404
key=invite(code()).raise_for_status().json()['id']
with database() as con:con.execute('UPDATE project_collaboration SET created=0,expires=1 WHERE id=?',(key,))
assert accept(key).status_code==404 and inbox()==[]
key=invite(code()).raise_for_status().json()['id'];member.post('/api/collaboration/invitations/'+key+'/decline').raise_for_status();assert summary().status_code==404
key=invite(code()).raise_for_status().json()['id'];accept(key).raise_for_status();member.delete('/api/collaboration/memberships/'+key).raise_for_status();assert summary().status_code==404
key=invite(code()).raise_for_status().json()['id'];accept(key).raise_for_status();auth.disable_account('owner.demo');assert summary().status_code==404
with database() as con:
    assert con.execute('SELECT state FROM project_collaboration WHERE id=?',(key,)).fetchone()['state']=='revoked'
    con.execute('UPDATE accounts SET disabled=0 WHERE username=?',('owner.demo',))
    assert not con.execute('PRAGMA foreign_key_check').fetchall()
assert summary().status_code==404
"""


class CollaborationSummary(unittest.TestCase):
    def test_invite_accept_metadata_only_and_revoke(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "collaboration.sqlite3"
            result = subprocess.run(
                [sys.executable, "-c", CASE],
                env={
                    **os.environ,
                    "BIS_AUTH_MODE": "account",
                    "BIS_LAB": "0",
                    "BIS_ACCEPTANCE": "0",
                    "STROYSVOD_DB": str(db),
                },
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
