"""Synthetic fresh account process; individual excerpt/original grants only."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_collaboration_summary import CASE as SETUP

CASE = (
    SETUP.split("c=code();", 1)[0]
    + r"""
from server import collaboration_sources

def checked(base,name,raw,scope='project'):
    key=owner.post(base+'/upload',params={'scope':scope,'block':'site'},files={'file':(name,raw)}).raise_for_status().json()['uploaded']
    d=owner.get(base+'/docs/'+key).raise_for_status().json()
    return review(base,d,scope)
def review(base,d,scope='project',status='confirmed'):
    owner.post(base+'/docs/'+d['id']+'/review',json={'kind':'record','scope':scope,'status':status,'version':d['revision'],'facts':[{'key':f['key'],'ref':f['ref'],'value':f['value'],'state':'confirmed'} for f in d['facts']]}).raise_for_status()
    return owner.get(base+'/docs/'+d['id']).raise_for_status().json()
def grant(base,doc,membership,lines=[0],**extra):
    return owner.post(base+'/collaboration-sources',json={'membership':membership,'doc':doc['id'],'revision':doc['revision'],'projectVersion':owner.post(base+'/activate').raise_for_status().json()['project']['version'],'lines':lines,**extra})
def member_base(pid):return '/api/collaboration/projects/'+pid+'/sources'
def denied(path,client=member):assert client.get(path).status_code==404,(path,client.get(path).status_code)
raw1='ОТКРЫТАЯ-СТРОКА-АЛЬФА\nСКРЫТАЯ-СТРОКА-БЕТА\nОТКРЫТАЯ-СТРОКА-ГАММА'.encode()
d=checked(base,'fixture.txt',raw1)
assert len(d['lines'])>=3,d['lines']
c=code();key=invite(c).raise_for_status().json()['id'];m=member_base(pid)
assert grant(base,d,key).status_code==404
accept(key).raise_for_status();assert member.get(m).json()==[]
assert grant(base,{**d,'revision':'stale'},key).status_code==404
assert grant(base,d,key,lines=[-1]).status_code==404
assert grant(base,d,key,lines=[0,0]).status_code==404
assert grant(base,d,key,lines=[True]).status_code==422
assert grant(base,d,key,allowOriginal='true').status_code==422
unreviewed=owner.get(base+'/docs/'+doc).raise_for_status().json()
assert grant(base,unreviewed,key).status_code==404
orgdoc=checked(base,'private-org.txt',b'ORG-SECRET',scope='organization')
assert grant(base,orgdoc,key).status_code==404
r=grant(base,d,key,lines=[0,2]).raise_for_status().json();g=r['id'];assert not r['allowOriginal']
assert grant(base,d,key).status_code==409
assert [x['id'] for x in member.get(m).raise_for_status().json()]==[g]
out=member.get(m+'/'+g).raise_for_status().json();assert [x['line'] for x in out['excerpts']]==[0,2]
assert 'БЕТА' not in str(out) and 'facts' not in out and 'history' not in out and 'digest' not in out
assert member.get(m+'/search',params={'q':'БЕТА'}).json()['results']==[]
assert len(member.get(m+'/search',params={'q':'АЛЬФА'}).json()['results'])==1
denied(m+'/'+g+'/file');denied(m+'/'+d['id']);denied(m+'/'+g,outsider);denied(m,outsider)
assert member.get(base+'/docs/'+d['id']).status_code==404
assert member.get(base+'/docs/'+d['id']+'/file').status_code==404
assert member.get(base+'/search',params={'q':'БЕТА'}).status_code==404
assert member.get(base+'/collaboration-sources').status_code==404
assert member.delete(base+'/collaboration-sources/'+g).status_code==404
p2=owner.post('/api/projects?own=company',json={'project':{'name':'Другой макет'},'blocks':[{'id':'company','type':'organization','kind':'Генподрядчик','name':'Фиктивная организация'},{'id':'site','type':'object','name':'Другой объект'}]}).raise_for_status().json()['project'];base2='/api/p/'+p2['id']
owner.post(base2+'/organization-bindings/company',json={'organization':org,'role':'Генподрядчик','version':p2['version']}).raise_for_status()
d2=checked(base2,'fixture.txt',b'SECOND-PROJECT-SECRET')
assert grant(base2,d2,key).status_code==404
owner.post(base2+'/collaboration',json={'code':code(),'block':'company','version':owner.post(base2+'/activate').raise_for_status().json()['project']['version']}).raise_for_status();key2=member.get('/api/collaboration/invitations').json()[0]['id'];accept(key2).raise_for_status()
assert grant(base,d,key2).status_code==404
denied(member_base(p2['id'])+'/'+g);denied(member_base(member_project)+'/'+g)
assert member.get(member_base(p2['id'])).json()==[]
assert owner.delete(base2+'/collaboration-sources/'+g).status_code==404
owner.delete(base+'/collaboration-sources/'+g).raise_for_status();denied(m+'/'+g);assert member.get(m).json()==[]
g2=grant(base,d,key,allowOriginal=True).raise_for_status().json()['id'];assert g2!=g
assert member.get(m+'/'+g2+'/file').content==raw1;denied(m+'/'+g);denied(m+'/'+g2+'/file',outsider)
with database() as con:con.execute('UPDATE files SET data=? WHERE project=? AND doc=?',(b'CORRUPTED',pid,d['id']))
denied(m+'/'+g2);denied(m+'/'+g2+'/file');assert member.get(m).json()==[]
with database() as con:con.execute('UPDATE files SET data=? WHERE project=? AND doc=?',(raw1,pid,d['id']))
assert member.get(m+'/'+g2+'/file').content==raw1
owner.post(base+'/docs/'+d['id']+'/blocks',json={'blocks':['company']}).raise_for_status();denied(m+'/'+g2)
owner.post(base+'/docs/'+d['id']+'/blocks',json={'blocks':['site']}).raise_for_status();denied(m+'/'+g2)
g3=grant(base,d,key).raise_for_status().json()['id']
d=review(base,d);denied(m+'/'+g3);g4=grant(base,d,key).raise_for_status().json()['id']
owner.delete(base+'/collaboration/'+key).raise_for_status();denied(m+'/'+g4);denied(m)
key=invite(code()).raise_for_status().json()['id'];accept(key).raise_for_status();denied(m+'/'+g4);assert member.get(m).json()==[]
g5=grant(base,d,key).raise_for_status().json()['id']
owner.delete(base+'/organization-bindings/company',params={'version':version()}).raise_for_status();denied(m+'/'+g5);bind();denied(m+'/'+g5)
g6=grant(base2,d2,key2,allowOriginal=True).raise_for_status().json()['id'];assert member.get(member_base(p2['id'])+'/'+g6+'/file').content==b'SECOND-PROJECT-SECRET'
auth.disable_account('owner.demo');denied(member_base(p2['id'])+'/'+g6)
with database() as con:assert not con.execute('PRAGMA foreign_key_check').fetchall()
"""
)


class CollaborationSources(unittest.TestCase):
    def test_individual_native_excerpt_original_and_revoke(self):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run(
                [sys.executable, "-c", CASE],
                check=False,
                env={
                    **os.environ,
                    "BIS_AUTH_MODE": "account",
                    "BIS_LAB": "0",
                    "BIS_ACCEPTANCE": "0",
                    "STROYSVOD_DB": str(Path(folder) / "collaboration-sources.sqlite3"),
                },
                capture_output=True,
                text=True,
                timeout=150,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
