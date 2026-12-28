"""Drawing notes are not specifications or geometric-volume calculations."""
import io
import shutil
import sys
import unittest
from hashlib import sha256
from unittest.mock import patch
from PIL import Image,ImageDraw,ImageFont
from fastapi import HTTPException

from server import pdf_notes as notes,pdf_tables as vt,technical_pages as tp
from server.extraction import DATA
from test_technical_pages import graph,doc

OCR=bool(shutil.which('tesseract') and (DATA/'rus.traineddata').is_file())


def drawing_note_pdf():
    """Two synthetic large drawing sheets, native titles (exact mark) plus
    raster drawing note and a competing table. Independent note values.
    """
    w,h=1110,760;images=[]
    for volume,depth in [('7,19','8,3'),('3,84','5,7')]:
        im=Image.new('RGB',(2220,1520),'white');d=ImageDraw.Draw(im)
        font=ImageFont.truetype('arial.ttf' if sys.platform=='win32' else 'DejaVuSans.ttf',29)
        # Table with a repeated query word/decoy number, distinct geometry.
        xs=[120,450,700,930];ys=[180,260,340,420]
        for x in xs:d.line((x,ys[0],x,ys[-1]),fill='black',width=3)
        for y in ys:d.line((xs[0],y,xs[-1],y),fill='black',width=3)
        for r,row in enumerate([['Наименование','Ед.','Кол-во'],['Бурение','м3','999,99'],['Песок','кг','12,6']]):
            for col,value in enumerate(row):d.text((xs[col]+15,ys[r]+20),value,font=font,fill='black')
        # Detached drawing geometry and a small-font note on the right.
        d.rectangle((250,600,900,1320),outline='black',width=3)
        d.ellipse((350,700,750,1100),outline='black',width=3)
        d.line((250,900,900,900),fill='black',width=2)
        d.line((550,600,550,1320),fill='black',width=2)
        # Note includes multiple numbers and unit glyphs. No inference of
        # volume from diameter/depth; text is the only evidence.
        note_font=ImageFont.truetype('arial.ttf' if sys.platform=='win32' else 'DejaVuSans.ttf',24)
        d.text((1010,1000),f'Скважина 400 мм глубиной {depth} м (V={volume} м3), способ бурения',font=note_font,fill='black')
        d.text((1005,1120),'Контроль перехода 85,1',font=note_font,fill='black')
        buf=io.BytesIO();im.save(buf,format='JPEG',quality=96);images.append(buf.getvalue())
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R 6 0 R] /Count 2 >>']
    for i,im in enumerate(images):
        page_id=3+i*3;img_id=page_id+1;contents_id=page_id+2
        objects.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}] /Resources << /Font << /F1 9 0 R >> /XObject << /Im1 {img_id} 0 R >> >> /Contents {contents_id} 0 R >>'.encode())
        objects.append(b'<< /Type /XObject /Subtype /Image /Width 2220 /Height 1520 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length '+str(len(im)).encode()+b' >>\nstream\n'+im+b'\nendstream')
        title='Plan ZK7' if i==0 else 'Specification ZK7'
        payload=f'q {w} 0 0 {h} 0 0 cm /Im1 Do Q\nBT /F1 20 Tf 60 720 Td ({title}) Tj ET'.encode()
        objects.append(b'<< /Length '+str(len(payload)).encode()+b' >>\nstream\n'+payload+b'\nendstream')
    objects.append(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')
    out=bytearray(b'%PDF-1.4\n');offsets=[0]
    for i,o in enumerate(objects,1):offsets.append(len(out));out.extend(f'{i} 0 obj\n'.encode()+o+b'\nendobj\n')
    at=len(out);out.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:out.extend(f'{offset:010} 00000 n \n'.encode())
    out.extend(f'trailer\n<< /Root 1 0 R /Size {len(offsets)} >>\nstartxref\n{at}\n%%EOF'.encode());return bytes(out)


def word(text,x0,y0,x1,y1,group=('1','1','1','1'),confidence=90):
    return dict(text=text,bounds=(x0,y0,x1,y1),group=group,confidence=confidence)


class NotesGeometry(unittest.TestCase):
    def test_local_runs_large_gap_and_excluded_grid_no_crossmix(self):
        words=[word('Скважина',10,10,75,25),word('3,84',81,10,110,25),word('бурения',116,10,173,25),
               word('999,99',500,10,550,25),word('бурения',550,10,600,25),
               word('Скважина',20,200,85,215,('2','2','2','2')),word('88,8',91,200,110,215,('2','2','2','2'))]
        c=notes.candidates(words,{'бурен','скважин'},[(0,180,130,230)],1,1)
        self.assertEqual(len(c),2)
        self.assertIn('3,84',c[0]['text']);self.assertNotIn('999',c[0]['text']);self.assertNotIn('88,8',str(c))
        self.assertIn('999,99',c[1]['text'])
        self.assertEqual(len(notes.local_runs(words)),3)

    def test_note_intent_not_material_dimension_or_explicit_table(self):
        d=doc('draw',[(2,'Specification ZK7')]);
        for q,expected in [('Какой объем бурения марки ZK7 по чертежу?',True),('Какая глубина марки ZK7 по чертежу?',True),
                           ('Сколько труб диаметром 219х8 для марки ZK7?',False),('Покажи таблицу глубин марки ZK7',False),('Сколько скважин марки ZK7',False),('Объем бурения по спецификации марки ZK7',False)]:
            s=tp.select(graph(q,(d,)));self.assertEqual(s.state,'selected');self.assertEqual(tp.note_requested(s,q,tp.wanted_terms(q,s)),expected,q)

    def test_note_anchor_does_not_use_page_or_dimension_number(self):
        self.assertEqual(tp.note_terms({'бурен','123','219х8','pdf','лист'}),{'бурен'})

    def test_worker_mismatch_blocks_publication_and_bounds_terms(self):
        with patch.object(notes.subprocess,'run',return_value=notes.subprocess.CompletedProcess([],0,stdout=b'{"page":2,"status":"unverified","source_sha256":"wrong","notes":[]}')):
            with self.assertRaises(HTTPException) as err:notes.inspect(b'synthetic',1,{'бурен'})
            self.assertEqual(err.exception.status_code,409)
        with patch.object(notes.subprocess,'run') as worker:
            with self.assertRaises(HTTPException):notes.inspect(b'synthetic',1,set())
            with self.assertRaises(HTTPException):notes.inspect(b'synthetic',1,{'x'*41})
            worker.assert_not_called()


@unittest.skipUnless(OCR,'Local Russian OCR required')
class RealNotes(unittest.TestCase):
    def test_selected_physical_page_note_and_decoy_table(self):
        raw=drawing_note_pdf();result=notes.inspect(raw,2,{'бурен','скважин'})
        self.assertEqual(result['source_sha256'],sha256(raw).hexdigest());self.assertEqual(result['status'],'unverified')
        self.assertTrue(result['notes'],result)
        strings=[n['text'] for n in result['notes']]+[r['text'] for n in result['notes'] for r in n['readings']]
        self.assertTrue(any('3.84' in v.replace(',','.') for v in strings),strings)
        self.assertFalse(any('7.19' in v.replace(',','.') or '999.99' in v.replace(',','.') for v in strings),strings)
        self.assertTrue(all(n['ref'].startswith('Стр. 2') and n['status']=='unverified' for n in result['notes']))
        self.assertTrue(all(len(n['readings'])==2 for n in result['notes']))
        self.assertTrue(all(r['status']=='unverified' for n in result['notes'] for r in n['readings']))
        self.assertNotIn('facts',result);self.assertNotIn('items',result)

    def test_expired_budget_no_ocr_fact(self):
        raw=drawing_note_pdf()
        with patch.object(notes,'WORK_SECONDS',0):result=notes.read_notes(raw,2,['бурен'])
        self.assertEqual(result['notes'],[]);self.assertIn('не завершено',result['warnings'][0])

    def test_actual_http_automatic_note_selects_right_page_no_table_or_mutation(self):
        from test_shared_library import session,project,upload
        raw=drawing_note_pdf();c=session();p=project(c,'Тестовые скважины')
        d=upload(c,p,'Проектная документация.pdf',raw,'project','site','design',confirm=False)
        url=p+'/docs/'+d['id'];query='Какой объем бурения марки ZK7 по чертежу?'
        with patch.object(vt,'inspect',side_effect=AssertionError('Нельзя читать чужую спецификацию вместо надписи')) as tables:
            r=c.post(p+'/command',json={'query':query,'automatic':True}).raise_for_status().json()['result']
        tables.assert_not_called();self.assertIn('физическая стр. 2',r['answer']);self.assertIn('надписи',r['answer'])
        self.assertRegex(r['answer'],r'3[.,]84');self.assertNotIn('7,19',r['answer']);self.assertNotIn('999,99',r['answer'])
        self.assertIn('Объём не вычислен',r['answer']);self.assertIsNone(r['context'])
        self.assertTrue(all(s['provisional'] and s['ref'].startswith('Стр. 2') for s in r['sources']))
        self.assertEqual(c.get(url).raise_for_status().json(),d);self.assertEqual(c.get(url+'/file').raise_for_status().content,raw)
