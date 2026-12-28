"""Engineering drawing grids can be connected, vertically merged and stacked.
All irregular-region OCR is raw visual text with bounding boxes, never cells.
"""
import io
import shutil
import sys
import unittest
from hashlib import sha256
from unittest.mock import patch

from PIL import Image,ImageDraw,ImageFont
from server import pdf_tables as vt
from server import pdf_grid_regions as rg
from server.extraction import DATA

OCR=bool(shutil.which('tesseract') and (DATA/'rus.traineddata').is_file())


def complex_scan():
    im=Image.new('RGB',(2500,1750),'white'); d=ImageDraw.Draw(im)
    f=ImageFont.truetype('arial.ttf' if sys.platform=='win32' else 'DejaVuSans.ttf',33)
    # Independent stacked specs on the *left* of a large technical drawing;
    # same x-span and material, different dimensions and decimal values.
    # Outer frame touches both, merged first column creates a short h-line.
    xs=[180,350,800,955,1170]
    boxes=[]
    for y,vals in ((155,['63,8','12,56','4,19']),(715,['1,82','7,46','23,5'])):
        ys=[y,y+95,y+190,y+285,y+380,y+475]
        boxes.append((xs[0],ys[0],xs[-1],ys[-1]))
        for x in xs:d.line((x,ys[0],x,ys[-1]),fill='black',width=3)
        for i,yy in enumerate(ys):
            # Vertical merge of first two data positions.
            d.line((xs[1] if i==3 else xs[0],yy,xs[-1],yy),fill='black',width=3)
        d.text((xs[0]+20,y-45),'Спецификация',font=f,fill='black')
        for row,values in enumerate([['Поз.','Наименование','Ед.','Кол-во'],['3','Труба','м',vals[0]],['4','Кабель','м',vals[1]],['','Профиль','м',vals[2]],['5','Марка','шт','18']]):
            for col,value in enumerate(values):d.text((xs[col]+17,ys[row]+24),value,font=f,fill='black')
        # Grid touches unrelated drawing line so strict connected-component
        # geometry must not swallow the entire drawing or lose the specs.
        d.line((xs[-1],ys[2],1450,ys[2]),fill='black',width=3)
    d.line((xs[0],40,xs[0],1500),fill='black',width=3)
    d.line((xs[0],40,2400,40),fill='black',width=3)
    d.rectangle((1500,180,2320,1150),outline='black',width=3)
    for y in (380,580,780,980):d.line((1500,y,2320,y),fill='black',width=3)
    for x in (1750,2050):d.line((x,180,x,1150),fill='black',width=3)
    # This is a drawing grid with no table headers/text evidence.
    d.text((1570,220),'A',font=f,fill='black');d.text((1880,420),'B',font=f,fill='black')
    d.text((2180,620),'999,99',font=f,fill='black')
    out=io.BytesIO();im.save(out,'PDF',quality=96)
    return out.getvalue(),boxes


def full_page_scan():
    im=Image.new('RGB',(1800,1500),'white'); d=ImageDraw.Draw(im)
    f=ImageFont.truetype('arial.ttf' if sys.platform=='win32' else 'DejaVuSans.ttf',31)
    xs=[110,250,780,1000,1220,1680];ys=[130,220,320,430,540,650,760,870,980,1100,1230]
    # Full-width horizontally merged title and vertically merged first
    # column of an engineering statement. Outer frame touches a footer.
    for i,x in enumerate(xs):d.line((x,ys[0] if i in (0,len(xs)-1) else ys[1],x,ys[-1]),fill='black',width=3)
    for i,y in enumerate(ys):d.line((xs[1] if i in (4,6,8) else xs[0],y,xs[-1],y),fill='black',width=3)
    d.text((xs[0]+25,ys[0]+25),'Ведомость материалов',font=f,fill='black')
    data=[['Поз.','Материал','Ед. изм.','Кол-во','Примечание'],['1','Кирпич','шт','148','Красный'],['2','Песок','кг','16,85',''],['','Цемент','кг','31,4',''],['3','Гвозди','кг','12,9',''],['','Шурупы','шт','62',''],['4','Провод','м','82,3',''],['','Канал','м','6,7',''],['5','Труба','м','19,2','']]
    for row,values in enumerate(data,1):
        for col,value in enumerate(values):d.text((xs[col]+18,ys[row]+24),value,font=f,fill='black')
    d.line((xs[-1],ys[-1],xs[-1],1440),fill='black',width=3);d.line((1300,1440,xs[-1],1440),fill='black',width=3)
    out=io.BytesIO();im.save(out,'PDF',quality=96)
    return out.getvalue(),(xs[0],ys[0],xs[-1],ys[-1])


def overlap_fraction(candidate,expected):
    return rg.overlap(candidate,expected)/rg.area(expected)


class RegionGeometry(unittest.TestCase):
    def test_closed_component_touching_merged_and_stacked_grids(self):
        raw,boxes=complex_scan();result=vt.detect_page_regions(raw,1)
        for box in boxes:
            found=[r for r in result['regions'] if overlap_fraction(r['bbox'],box)>.9 and rg.area(r['bbox'])<1.35*rg.area(box)]
            self.assertTrue(found,(box,result))
        # No candidate may span both stacked tables.
        self.assertFalse(any(all(overlap_fraction(r['bbox'],b)>.7 for b in boxes) for r in result['regions']),result)

    def test_full_page_merged_statement(self):
        raw,box=full_page_scan();result=vt.detect_page_regions(raw,1)
        self.assertTrue(any(overlap_fraction(r['bbox'],box)>.83 and rg.area(r['bbox'])<1.15*rg.area(box) for r in result['regions']),result)

    def test_region_words_do_not_imply_cells(self):
        self.assertEqual(vt.region_kind([{'text':'A 9'},{'text':'B 6'}]),'')
        self.assertEqual(vt.region_kind([{'text':'Спецификация'},{'text':'Материал Ед. Кол-во'}]),'table-like')
        self.assertEqual(vt.region_kind([{'text':'Ресурс 1'},{'text':'Кабель 4'}]),'unclassified')

    def test_adjacent_column_spans_not_connected_by_page_border(self):
        h=[];v=[]
        for top in (20,152):
            for y in (top,top+30,top+60,top+90,top+120):h.append((y,20,220))
            for x in (70,130,220):v.append((x,top,top+120))
        v.append((20,0,300));h.append((0,20,500));h.append((80,220,400))
        regions=rg.regions(h,v,(330,520))
        self.assertEqual(len(regions),2,regions)
        self.assertTrue(any(r['bounds'][3]<=140 for r in regions))
        self.assertTrue(any(r['bounds'][1]>=152 for r in regions))


@unittest.skipUnless(OCR,'Local Russian OCR required')
class RealIrregularOCR(unittest.TestCase):
    def test_raw_rows_from_two_stacked_merged_specs_not_drawing_grid(self):
        raw,boxes=complex_scan();digest=sha256(raw).hexdigest();result=vt.inspect(raw,1)
        selected=[]
        for box in boxes:
            candidates=[t for t in result['tables'] if overlap_fraction(t['bbox'],box)>.9 and rg.area(t['bbox'])<1.35*rg.area(box)]
            self.assertEqual(len(candidates),1,(box,result['warnings'],[t['bbox'] for t in result['tables']]))
            table=candidates[0];self.assertEqual(table['mode'],'region');self.assertEqual(table['cells'],[])
            self.assertTrue(table['rows']);self.assertEqual(table['status'],'unverified');self.assertIn('preview_png',table)
            for row in table['rows']:
                self.assertEqual(row['status'],'unverified');self.assertIn('OCR-строка',row['ref']);self.assertNotIn('qty',row)
                for word in row['words']:
                    self.assertEqual(word['status'],'unverified');self.assertNotIn('qty',word)
                    self.assertTrue(row['bbox'][0]<=word['bbox'][0]<=word['bbox'][2]<=row['bbox'][2])
            selected.append(table)
        for table,own,other in zip(selected,(['63.8','12.56','4.19'],['1.82','7.46','23.5']),(['1.82','7.46','23.5'],['63.8','12.56','4.19'])):
            words=[(w['text'].replace(',','.'),(w.get('second_reading') or '').replace(',','.')) for r in table['rows']+table.get('alternate_rows',[]) for w in r['words']]
            for val in own:self.assertTrue(any(val in pair for pair in words),(val,words))
            for val in other:self.assertFalse(any(val in pair for pair in words),(val,words))
        self.assertEqual(len(result['tables']),2,result['warnings'])
        self.assertTrue(all(t.get('alternate_rows') for t in selected))
        self.assertTrue(all(t.get('alternate_warning') for t in selected))
        self.assertEqual(result['source_sha256'],digest);self.assertNotIn('facts',result);self.assertNotIn('items',result)

    def test_full_page_merged_table_reading(self):
        raw,box=full_page_scan();result=vt.inspect(raw,1)
        candidates=[t for t in result['tables'] if overlap_fraction(t['bbox'],box)>.83]
        self.assertEqual(len(candidates),1,(result['warnings'],[t['bbox'] for t in result['tables']]))
        table=candidates[0];self.assertEqual(table['mode'],'region');self.assertEqual(table['cells'],[])
        strings=[w['text'].replace(',','.') for r in table['rows']+table.get('alternate_rows',[]) for w in r['words']]
        self.assertTrue(all(any(v==s for s in strings) for v in ('148','16.85','31.4','62','19.2')),strings)
        self.assertNotIn('facts',result)

    def test_irregular_http_read_does_not_modify_source_or_index(self):
        from test_shared_library import session,project,upload
        raw,box=full_page_scan();c=session();p=project(c,'Ведомость без подтверждения')
        doc=upload(c,p,'Ведомость.pdf',raw,'project','site','estimate',confirm=False)
        url=p+'/docs/'+doc['id'];result=c.get(url+'/visual-tables/1',params={'revision':doc['revision']}).raise_for_status().json()
        self.assertTrue(any(t.get('mode')=='region' and overlap_fraction(t['bbox'],box)>.83 for t in result['tables']))
        self.assertEqual(result['source_sha256'],sha256(raw).hexdigest());self.assertEqual(result['revision'],doc['revision'])
        self.assertEqual(c.get(url).raise_for_status().json(),doc)
        self.assertEqual(c.get(url+'/file').raise_for_status().content,raw)
        self.assertNotIn('facts',result);self.assertNotIn('items',result)

    def test_bound_region_is_read_only_and_worker_does_not_output_geometry_errors_as_success(self):
        raw,_=complex_scan()
        with patch.object(vt,'tsv',return_value=None):
            result=vt.inspect_page(raw,1)
        self.assertTrue(any('не завершено' in w for w in result['warnings']))
        self.assertFalse(any(t.get('mode')=='region' and t.get('rows') for t in result['tables']))
