"""High-DPI word-box rereads preserve exact raw readings, including decimals."""
import copy
import json
import shutil
import unittest
from hashlib import sha256
from unittest.mock import patch
from fastapi import HTTPException

from server import pdf_numeric as pn,pdf_tables as vt
from server.extraction import DATA
from test_pdf_irregular_regions import complex_scan

OCR=bool(shutil.which('tesseract') and (DATA/'rus.traineddata').is_file())


def fixture(raw=b'PDF synthetic bytes',page=1):
    def word(text,box,conf):return dict(text=text,bbox=box,confidence=conf,status='unverified')
    def row(n,text,box,words,alternate=False):
        return dict(ref=f'Стр. {page} · визуальная область 1 · '+('повторная OCR-строка ' if alternate else 'OCR-строка ')+str(n),
                    text=text,bbox=box,status='unverified',words=words)
    return dict(page=page,status='unverified',source_sha256=sha256(raw).hexdigest(),warnings=[],tables=[
        dict(ref=f'Стр. {page} · визуальная область 1',status='unverified',mode='region',
             rows=[row(1,'Профиль 731 4,2',[10,20,160,35],[word('Профиль',[10,20,50,35],96),word('731',[80,20,100,35],76),word('4,2',[110,20,125,35],90)]),
                   row(2,'Кабель 9,9',[10,50,160,65],[word('Кабель',[10,50,50,65],92),word('9,9',[80,50,100,65],55)])],
             alternate_rows=[row(1,'731',[80,20,100,35],[word('731',[80,20,100,35],35)],True),row(2,'4.2',[110,20,125,35],[word('4.2',[110,20,125,35],94)],True)])])


class NumericSelection(unittest.TestCase):
    def test_same_word_location_dedup_and_wanted_material_band(self):
        z=fixture();ids=pn.selected_ids(z,{'профиль'},suspicious_only=False)
        cs={c['id']:c for c in pn.candidates(z)}
        self.assertEqual([cs[i]['text'] for i in ids],['731','4,2'])
        self.assertEqual(pn.selected_ids(z,{'профил'},suspicious_only=False),ids)
        self.assertEqual(pn.selected_ids(z,{'труба'},suspicious_only=False),[])
        ids=pn.selected_ids(z)
        self.assertEqual({cs[i]['text'] for i in ids},{'731','9,9'})
        self.assertEqual(pn.compare_spelling('4,2'),pn.compare_spelling('4.2'))
        self.assertNotEqual(pn.compare_spelling('731'),pn.compare_spelling('73,1'))

    def test_matching_neighbor_regions_share_bounded_numeric_reread_budget(self):
        # Same product in two specifications, unrelated raw numeric columns.
        # Global confidence ranking previously exhausted all checks on the
        # first one merely because its OCR had more suspicious words.
        def region(n, values, confidence, y):
            ref=f"Стр. 4 · визуальная область {n}"
            words=[dict(text='Песок',bbox=[10,y,70,y+10],confidence=92,status='unverified')]
            for j,value in enumerate(values):
                x=80+30*j
                words.append(dict(text=value,bbox=[x,y,x+20,y+10],confidence=confidence,status='unverified'))
            return dict(ref=ref,status='unverified',mode='region',rows=[
                dict(ref=ref+' · OCR-строка 2',text='Песок '+' '.join(values),bbox=[10,y,240,y+10],
                     status='unverified',words=words)])
        z=dict(status='unverified',tables=[region(1,['G42','17,2','36,8','9,5'],14,20),region(2,['0,71'],81,60)])
        cs={c['id']:c for c in pn.candidates(z)}
        ids=pn.selected_ids(z,{'песок'},suspicious_only=False)
        self.assertEqual(len(ids),pn.MAX_WORDS)
        reread=[cs[i] for i in ids]
        self.assertEqual([e['table_ref'] for e in reread[:2]], [z['tables'][0]['ref'],z['tables'][1]['ref']])
        self.assertIn('0,71',[e['text'] for e in reread])
        self.assertEqual({e['table_ref'] for e in reread}, {t['ref'] for t in z['tables']})
        # Ordinary suspicious-only inspection must not spend a check on a
        # high-confidence neighbor just to balance regions.
        self.assertTrue(all(cs[i]['table_ref']==z['tables'][0]['ref']
                            for i in pn.selected_ids(z,{'песок'})))
        self.assertEqual(pn.selected_ids(z,{'щебень'},suspicious_only=False),[])

    def test_forged_token_stale_digest_oversize_no_worker(self):
        raw=b'PDF synthetic bytes';z=fixture(raw);ids=[c['id'] for c in pn.candidates(z)]
        with patch.object(pn.subprocess,'run') as worker:
            for bad,chosen in ((z,['unknown']),({**z,'source_sha256':'wrong'},ids[:1]),(z,ids),
                               ({**z,'status':'confirmed'},ids[:1])):
                with self.subTest(chosen=chosen):
                    with self.assertRaises(HTTPException):pn.reread(raw,bad,chosen)
            worker.assert_not_called()

    def test_worker_cannot_change_original_word_bbox_or_text(self):
        raw=b'PDF synthetic bytes';z=fixture(raw);chosen=pn.candidates(z)[0]
        result={'page':1,'source_sha256':sha256(raw).hexdigest(),'status':'unverified','words':[
            {**chosen,'text':'NOT ORIGINAL','status':'unverified','readings':[]}]}
        with patch.object(pn.subprocess,'run',return_value=pn.subprocess.CompletedProcess([],0,stdout=json.dumps(result).encode())):
            with self.assertRaises(HTTPException) as error:pn.reread(raw,z,[chosen['id']])
        self.assertEqual(error.exception.status_code,409)

    def test_failure_preserves_initial_inspection(self):
        z=fixture();original=copy.deepcopy(z)
        with patch.object(pn,'reread',side_effect=HTTPException(422,'OCR не завершено')):
            result=pn.enhance(b'PDF synthetic bytes',z)
        self.assertEqual(z,original);self.assertEqual(result['tables'],original['tables'])
        self.assertIn('OCR не завершено',result['warnings']);self.assertNotIn('numeric_checks',result)

    def test_caps_and_raw_candidate_spelling(self):
        z=fixture();self.assertFalse(pn.numeric_like('Труба'));self.assertTrue(pn.numeric_like('2З5'))
        self.assertFalse(pn.valid_bbox([0,0,1000,1000]));self.assertFalse(pn.valid_bbox([0,0,float('nan'),12]))
        self.assertTrue(pn.valid_bbox([10,20,20,30]))
        original=copy.deepcopy(z);cs=pn.candidates(z)
        self.assertIn('4,2',[c['text'] for c in cs]);self.assertIn('4.2',[c['text'] for c in cs]);self.assertEqual(z,original)


@unittest.skipUnless(OCR,'Local Russian OCR required')
class RealNumeric(unittest.TestCase):
    def test_independent_rerender_preserves_decimal_candidates_in_synthetic_grid(self):
        raw,boxes=complex_scan();z=vt.inspect(raw,1)
        # The known Tube quantity is in the second table, first data row,
        # last column. Pick the same physical word across OCR engines: Linux
        # may initially read 182 and Windows 1,62 (with 1,82 in its alternate).
        # Do not select a word by recognizing the very spelling under test.
        left,top,right,bottom=boxes[1]
        row_height=(bottom-top)/5
        target=(left+.75*(right-left),top+row_height,right,top+2*row_height)
        def in_target(c):
            a,b,x,y=c['bbox']
            return target[0]<=a<x<=target[2] and target[1]<=b<y<=target[3]
        cs=pn.candidates(z);physical=[c for c in cs if in_target(c)]
        chosen=[c for c in physical if c['pass_name']=='initial']
        self.assertEqual(len(chosen),1,[(c['text'],c['bbox']) for c in cs])
        entry=chosen[0];original=copy.deepcopy(z)
        result=pn.reread(raw,z,[entry['id']]);self.assertEqual(z,original)
        self.assertEqual(result['source_sha256'],sha256(raw).hexdigest());self.assertEqual(result['status'],'unverified')
        word=result['words'][0];self.assertEqual(word['text'],entry['text']);self.assertEqual(word['bbox'],entry['bbox'])
        self.assertEqual({r['psm'] for r in word['readings']},{7,8,13})
        self.assertTrue(any(r['text'] for r in word['readings']),word)
        self.assertTrue(all(r['status']=='unverified' and 'qty' not in r for r in word['readings']))
        self.assertTrue(all(r['crop_bbox'][0]<=entry['bbox'][0]<=entry['bbox'][2]<=r['crop_bbox'][2]
                            and r['crop_bbox'][1]<=entry['bbox'][1]<=entry['bbox'][3]<=r['crop_bbox'][3]
                            for r in word['readings']))
        original_spellings={pn.compare_spelling(c['text']) for c in physical}
        new_spellings={pn.compare_spelling(r['text']) for r in word['readings'] if r['text']}
        # If the engine initially missed the decimal, the reread must recover
        # it. If the existing alternate already contains the literal, preserve
        # that valid raw candidate even if the next crop remains uncertain.
        self.assertIn('1.82',original_spellings|new_spellings,{'initial':physical,'reread':word})
        if '1.82' in original_spellings:
            print('Synthetic decimal 1,82 already present in raw OCR candidates; independently reread without choosing truth.')
        else:
            self.assertIn('1.82',new_spellings,word)
            print('Synthetic decimal 1,82 recovered in independent high-resolution reread.')
        if len(new_spellings|{pn.compare_spelling(word['text'])})>1:
            self.assertIn('расходятся',word['warning'])
        self.assertNotIn('facts',result);self.assertNotIn('items',result)

    def test_expired_budget_keeps_all_requested_words_unverified(self):
        raw,_=complex_scan();words=pn.candidates(fixture(raw))[:2]
        with patch.object(pn,'WORK_SECONDS',0),patch.object(vt,'tsv') as worker:
            result=pn.read_words(raw,1,words)
        worker.assert_not_called();self.assertEqual(len(result['words']),2)
        self.assertTrue(all(w['status']=='unverified' and not w['readings'] and 'Лимит' in w['warning'] for w in result['words']))

    def test_word_outside_page_rejected_in_worker(self):
        raw,_=complex_scan();word=pn.candidates(fixture(raw))[0]
        word['bbox']=[3500,3500,3520,3520]
        with self.assertRaises(ValueError):pn.read_words(raw,1,[word])


class API(unittest.TestCase):
    def test_visual_and_chat_automatic_numeric_preview_without_promotion(self):
        from test_shared_library import session,project,upload
        from test_technical_pages import multipage_pdf
        c=session();p=project(c,'Техническая проверка');raw=multipage_pdf()
        doc=upload(c,p,'Рабочая документация.pdf',raw,'project','site','design',confirm=False)
        url=p+'/docs/'+doc['id']
        def inspection(data,page):return fixture(data,page)
        def checks(data,z,ids):
            cs={w['id']:w for w in pn.candidates(z)}
            return dict(page=z['page'],source_sha256=sha256(data).hexdigest(),status='unverified',words=[
                {**cs[i],'status':'unverified','warning':'НЕ ПРОВЕРЕНО. Чтения расходятся.',
                 'readings':[{'text':'73,1','psm':8,'confidence':91,'render_scale':9,'status':'unverified'}]} for i in ids])
        with patch.object(vt,'inspect',side_effect=inspection),patch.object(pn,'reread',side_effect=checks) as worker:
            visual=c.get(url+'/visual-tables/2',params={'revision':doc['revision']}).raise_for_status().json()
            chat=c.post(p+'/command',json={'query':'Сколько профиля марки K7 по чертежу?','automatic':True}).raise_for_status().json()['result']
        self.assertEqual(worker.call_count,2)
        self.assertTrue(visual['numeric_checks']['words']);self.assertIn('731',chat['answer']);self.assertIn('73,1',chat['answer']);self.assertIn('не подтверждение',chat['answer'])
        self.assertTrue(all(s['provisional'] and s['visualInspection'] for s in chat['sources']));self.assertIsNone(chat['context'])
        self.assertEqual(c.get(url).raise_for_status().json(),doc);self.assertEqual(c.get(url+'/file').raise_for_status().content,raw)
