"""Visual-grid OCR is a provisional, source-bounded inspection, not an estimator."""
import base64
import io
import shutil
import sys
import unittest
from hashlib import sha256
from unittest.mock import patch

import numpy as np
from PIL import Image,ImageDraw,ImageFont

from server import pdf_tables as vt
from server.extraction import DATA

OCR=bool(shutil.which('tesseract') and (DATA/'rus.traineddata').is_file())


def raster_tables():
    """Two independently placed small tables in a large scanned drawing."""
    im=Image.new('RGB',(2400,1600),'white'); draw=ImageDraw.Draw(im)
    font=ImageFont.truetype('arial.ttf' if sys.platform=='win32' else 'DejaVuSans.ttf',34)
    # Deliberately different subjects/values and grid sizes; one shared
    # material name must not cause quantities to cross table boundaries.
    for x,y,widths,heights,rows in (
        (190,140,[360,160,220],[100,100,110], [['Материал','Ед.','Объём'],['Раствор','л','37,6'],['Песок','кг','8,31']]),
        (1310,290,[380,170,180],[95,100,110], [['Ресурс','Ед.','Кол-во'],['Раствор','л','0,84'],['Щебень','кг','16,25']]),
    ):
        xs=[x];ys=[y]
        for width in widths: xs.append(xs[-1]+width)
        for height in heights: ys.append(ys[-1]+height)
        for xx in xs: draw.line((xx,ys[0],xx,ys[-1]),fill='black',width=3)
        for yy in ys: draw.line((xs[0],yy,xs[-1],yy),fill='black',width=3)
        for i,row in enumerate(rows):
            for j,text in enumerate(row):draw.text((xs[j]+24,ys[i]+25),text,font=font,fill='black')
    # Drawing geometry, not a tabular quantity; detached and ignored.
    draw.ellipse((150,850,1020,1450),outline='black',width=3)
    draw.line((260,1000,990,1350),fill='black',width=3)
    draw.text((130,770),'Разрез 3-3',font=font,fill='black')
    draw.text((1420,1000),'НЕ ТАБЛИЦА 999,9',font=font,fill='black')
    out=io.BytesIO();im.save(out,'PDF',quality=95)
    return out.getvalue()


def vector_tables():
    """Native CAD-style strokes on a large sheet with deliberately wrong text map."""
    height=1700
    content=['0 G 0 g 0.9 w']
    def line(x,y,a,b):content.append(f'{x} {height-y} m {a} {height-b} l S')
    def text(x,y,value):content.append(f'BT /F1 14 Tf {x} {height-y} Td ({value}) Tj ET')
    for x,y,ws,hs,rows in (
        (160,130,[190,90,115],[42,40,49],[['Material','Unit','Plan'],['B25','m3','45.7'],['Steel','kg','18.63']]),
        (700,192,[190,90,125],[45,52,50],[['Part','Unit','Actual'],['B25','m3','3.86'],['Mesh','kg','0.45']]),
    ):
        xs=[x];ys=[y]
        for w in ws:xs.append(xs[-1]+w)
        for h in hs:ys.append(ys[-1]+h)
        for xx in xs:line(xx,ys[0],xx,ys[-1])
        for yy in ys:line(xs[0],yy,xs[-1],yy)
        for i,row in enumerate(rows):
            for j,value in enumerate(row):text(xs[j]+11,ys[i]+27,value)
    # A hidden native layer with values not present in the rendered table.
    content.append('BT /F1 18 Tf 3 Tr 173 1480 Td (999.99) Tj ET')
    line(1500,300,1900,300);line(1500,300,1500,700)
    # A misleading ToUnicode map (CAD extraction may not match rendered glyphs).
    cmap=("/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
          "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
          "/CMapName /Bad-UCS def\n/CMapType 2 def\n1 begincodespacerange\n<00> <ff>\nendcodespacerange\n"
          "10 beginbfchar\n"+'\n'.join(f'<{ord(d):02x}> <0039>' for d in '0123456789')+
          "\nendbfchar\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n").encode()
    def stream(data):return b'<< /Length '+str(len(data)).encode()+b' >>\nstream\n'+data+b'\nendstream'
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
             b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 2400 1700] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
             b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R >>',stream('\n'.join(content).encode()),stream(cmap)]
    out=bytearray(b'%PDF-1.4\n');offsets=[0]
    for i,obj in enumerate(objects,1):offsets.append(len(out));out.extend(f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n')
    xref=len(out);out.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:out.extend(f'{offset:010} 00000 n \n'.encode())
    out.extend(f'trailer\n<< /Root 1 0 R /Size {len(offsets)} >>\nstartxref\n{xref}\n%%EOF'.encode())
    return bytes(out)


def cell(table,row,col):return next(c for c in table['cells'] if c['row']==row and c['column']==col)


class Geometry(unittest.TestCase):
    def test_adjacent_grids_and_merged_header_preserve_physical_cells(self):
        # First grid has a merged title spanning row 1. Its second row
        # has two cells. Next independent grid has distinct geometry.
        h=[(y,10,110) for y in (10,40,70,100)]+[(y,150,250) for y in (20,50,80)]
        v=[(10,10,100),(60,40,100),(110,10,100)]+[(x,20,80) for x in (150,190,250)]
        regions,w=vt.grid_regions(h,v)
        self.assertEqual(w,[])
        self.assertEqual([r['bounds'] for r in regions],[(10,10,110,100),(150,20,250,80)])
        self.assertEqual(regions[0]['rows'][0],[(10,10,110,40)])
        self.assertEqual(regions[0]['rows'][1],[(10,40,60,70),(60,40,110,70)])

    def test_broken_or_attached_strokes_never_disappear_into_cells(self):
        base_h=[(y,10,110) for y in (10,40,70,100)]
        base_v=[(x,10,100) for x in (10,60,110)]
        for hs,vs in ((base_h[:2]+[(70,10,60)]+base_h[3:],base_v),
                      (base_h,base_v+[(90,10,54)]),
                      (base_h+[(40,5,110)],base_v),
                      (base_h,base_v+[(130,10,100)]+[(110,40,90)])):
            with self.subTest(h=hs,v=vs):
                regions,w=vt.grid_regions(hs,vs)
                self.assertEqual(regions,[]);self.assertTrue(w)

    def test_word_assignment_rejects_crossing_or_outside_boxes(self):
        ws=[dict(bounds=b,group=('1','1','1','1'),text=t,confidence=98) for b,t in (
            ((3,3,14,15),'материал'),((30,3,41,15),'8.31'),((10,4,31,17),'mixed'),((55,5,58,12),'999'))]
        assigned,crossing=vt.assign_words(ws,[(0,0,20,20),(25,0,50,20)])
        self.assertEqual([[w['text'] for w in cell] for cell in assigned],[['материал'],['8.31']])
        self.assertEqual(crossing,{0,1})
        self.assertEqual(vt.reading(assigned[1]),('8.31',98))

    def test_raster_geometry_bounded_noisy_and_thick_marks(self):
        mask=np.zeros((150,200),dtype=bool)
        for y in (10,40,70):mask[y:y+2,20:150]=True
        for x in (20,80,149):mask[10:72,x:x+2]=True
        mask[90:140,30:120]=True
        with patch.object(vt,'MAX_GRID_SEGMENTS',1):self.assertIsNone(vt.axis_segments(mask))
        regions,w=vt.grid_regions(vt.axis_segments(mask),vt.axis_segments(mask.T))
        self.assertEqual(len(regions),1);self.assertEqual(len(regions[0]['rows']),2)
        self.assertEqual(w,[])

    def test_malformed_or_missing_engine_output_is_not_a_success(self):
        from fastapi import HTTPException
        for payload in (b'not json',b'{"page":1,"status":"unverified","source_sha256":"wrong"}', b'{"error":"invalid"}'):
            with self.subTest(payload=payload),patch.object(vt.subprocess,'run',return_value=vt.subprocess.CompletedProcess([],0,stdout=payload)):
                with self.assertRaises(HTTPException):vt.inspect(b'synthetic',1)

    def test_deadline_and_missing_ocr_leave_visible_warnings(self):
        with patch.object(vt,'WORK_SECONDS',0):
            result=vt.inspect_page(raster_tables(),1)
        self.assertEqual(result['tables'],[])
        self.assertTrue(any('лимит времени' in w or 'не установлен' in w for w in result['warnings']))
        with patch.object(vt,'DATA',vt.DATA/'missing'):
            result=vt.inspect_page(raster_tables(),1)
        self.assertEqual(result['tables'],[]);self.assertTrue(any('не установлен' in w for w in result['warnings']))


@unittest.skipUnless(OCR,'Local Russian OCR required')
class RealTables(unittest.TestCase):
    def assert_provisional(self,result,raw):
        self.assertEqual(result['status'],'unverified')
        self.assertEqual(result['source_sha256'],sha256(raw).hexdigest())
        self.assertEqual(len(result['tables']),2,result['warnings'])
        self.assertNotIn('facts',result);self.assertNotIn('items',result)
        self.assertTrue(any('НЕ ПРОВЕРЕНО' in w for w in result['warnings']))
        for table in result['tables']:
            self.assertEqual(table['status'],'unverified')
            self.assertTrue(base64.b64decode(table['preview_png']).startswith(b'\x89PNG'))
            for c in table['cells']:
                self.assertEqual(c['status'],'unverified');self.assertTrue(c['ref'].startswith('Стр. 1 · визуальная таблица'))
                self.assertTrue(table['bbox'][0]<=c['bbox'][0]<c['bbox'][2]<=table['bbox'][2])
                self.assertTrue(table['bbox'][1]<=c['bbox'][1]<c['bbox'][3]<=table['bbox'][3])
        self.assertLess(result['tables'][0]['bbox'][2],result['tables'][1]['bbox'][0])

    def test_scanned_adjacent_independent_tables(self):
        raw=raster_tables();result=vt.inspect(raw,1);self.assert_provisional(result,raw)
        a,b=result['tables']
        for table,values in ((a,['37,6','8,31']),(b,['0,84','16,25'])):
            for row,value in zip((2,3),values):
                c=cell(table,row,3)
                # Keep both readings if they differ. No normalized/selected
                # numeric field is returned, irrespective of confidence.
                self.assertIn(value.replace(',','.'),[(v or '').replace(',','.') for v in (c['text'],c.get('second_reading'))], c)
                self.assertNotIn('qty',c)
        self.assertNotIn('999,9',str([c['text'] for t in result['tables'] for c in t['cells']]))

    def test_vector_large_sheet_wrong_native_map_hidden_layer(self):
        raw=vector_tables();result=vt.inspect(raw,1);self.assert_provisional(result,raw)
        for table,values in zip(result['tables'],(['45.7','18.63'],['3.86','0.45'])):
            for row,value in zip((2,3),values):
                c=cell(table,row,3)
                self.assertIn(value,[c['text'],c.get('second_reading')],c)
        self.assertFalse(any('999' in c['text'] for t in result['tables'] for c in t['cells']))
        # Plan/actual labels are not assigned a source role or trusted values.
        self.assertFalse(any('sourceRole' in c or 'qty' in c for t in result['tables'] for c in t['cells']))

    def test_disagreement_is_not_resolved_or_hidden(self):
        raw=raster_tables();calls=[]
        real=vt.tsv
        def deliberately_disagree(image,psm,deadline,max_seconds):
            words=real(image,psm,deadline,max_seconds)
            if psm==7 and words and not calls:
                calls.append(True);words[0]['text']='999,99'
            return words
        with patch.object(vt,'tsv',side_effect=deliberately_disagree):result=vt.inspect_page(raw,1)
        cs=[c for t in result['tables'] for c in t['cells'] if c.get('second_reading')=='999,99']
        self.assertEqual(len(cs),1);self.assertNotEqual(cs[0]['text'],'999,99')
        self.assertIn('отличается',cs[0]['warning']);self.assertEqual(cs[0]['status'],'unverified')

    def test_api_owner_revision_original_and_no_document_mutation(self):
        from test_shared_library import session,project,upload
        c=session();p=project(c,'Проверка таблиц PDF')
        raw=vector_tables();doc=upload(c,p,'spec.pdf',raw,'project','site','design',confirm=False)
        url=p+'/docs/'+doc['id'];route=url+'/visual-tables/1'
        q={'revision':doc['revision']}
        result=c.get(route,params=q).raise_for_status().json();self.assert_provisional(result,raw)
        self.assertEqual(result['revision'],doc['revision'])
        self.assertEqual(c.get(url).raise_for_status().json(),doc)
        self.assertEqual(c.get(url+'/file').raise_for_status().content,raw)
        self.assertEqual(c.get(route,params={'revision':'old'}).status_code,409)
        self.assertEqual(c.get(url+'/visual-tables/999',params=q).status_code,422)
        self.assertEqual(c.get(url+'/visual-tables/2',params=q).status_code,422)
        other=session();self.assertIn(other.get(route,params=q).status_code,(403,404))
