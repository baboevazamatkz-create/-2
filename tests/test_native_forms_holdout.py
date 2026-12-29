import io
import unittest
from docx import Document
from server.artifacts import mark_document_draft
from server.draft_privacy import verify_direct_letter
from test_shared_library import project,session,upload

QUERY='Составь письмо с просьбой согласовать маршрут доставки кабеля'

def specimen(old=None, part='table'):
    d=Document()
    d.sections[0].header.paragraphs[0].text='Фирменный колонтитул Маяк'
    d.add_paragraph('Исходящая корреспонденция')
    d.add_paragraph('{{Текст письма}}')
    d.add_paragraph('Подпись: {{Подписант}}')
    if old:
        if part=='table':
            d.add_table(rows=1, cols=1).cell(0,0).text=old
        else:
            d.sections[0].footer.paragraphs[0].text=old
    b=io.BytesIO()
    d.save(b)
    return b.getvalue()

class NativeFormHoldout(unittest.TestCase):
    def check(self, old, part, safe=False):
        c=session();p=project(c,'Объект Ирис')
        source=specimen(old,part)
        doc=upload(c,p,'Бланк исходящего письма.docx',source,'organization','company','letter_form')
        res=c.post(p+'/command',json={'query':QUERY,'automatic':True}).raise_for_status().json()
        self.assertTrue(res['project']['drafts'],res['result'])
        d=res['project']['drafts'][-1]
        result=c.get(p+'/orders/'+d['id']+'/word')
        if safe:
            self.assertEqual(result.status_code,200,result.text[:150] if result.status_code!=200 else '')
        if result.status_code==200:
            out=Document(io.BytesIO(result.content))
            all_text='\n'.join([p.text for p in out.paragraphs]+[c.text for t in out.tables for r in t.rows for c in r.cells]+[p.text for sec in out.sections for p in sec.header.paragraphs+sec.footer.paragraphs])
            if safe:
                self.assertIn(old,all_text)
            else:
                self.assertNotIn(old,all_text,'stale filled text was exported on stationery')
        else:
            self.assertEqual(result.status_code,409)
        self.assertEqual(c.get(p+'/docs/'+doc['id']+'/file').content,source)

    def test_old_table_fields(self):
        for old in ('Кому: ООО «Старый получатель»','Исх. № 872 от 12.05.2018','Сумма задолженности: 843129 руб.'):
            with self.subTest(old=old):
                self.check(old,'table')

    def test_old_footer_fields(self):
        for old in ('Кому: ООО «Старый получатель»','Исх. № 872 от 12.05.2018'):
            with self.subTest(old=old):
                self.check(old,'footer')

    def test_static_native_stationery_is_kept(self):
        self.check('ИНН 1234567890 · телефон +7 (800) 123-45-67','table',safe=True)

    def test_split_cell_value_is_not_static_branding(self):
        d=Document(io.BytesIO(specimen()))
        row=d.add_table(rows=1,cols=2).rows[0]
        row.cells[0].text='Дата письма'
        row.cells[1].text='12 апреля'
        b=io.BytesIO();d.save(b)
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as e:
            verify_direct_letter(b.getvalue(),{'blocks':[]})
        self.assertEqual(e.exception.status_code,409)

    def test_draft_marker_in_every_active_header(self):
        d=Document(io.BytesIO(specimen()))
        section=d.sections[0]
        section.different_first_page_header_footer=True
        d.settings.odd_and_even_pages_header_footer=True
        section.first_page_header.paragraphs[0].text='Фирменный первый лист'
        section.even_page_header.paragraphs[0].text='Фирменный чётный лист'
        b=io.BytesIO(); d.save(b)
        provenance='Принадлежность шапки — OCR; имя руководителя — нативная карточка'
        result=mark_document_draft(b.getvalue(),provenance=provenance)
        out=Document(io.BytesIO(mark_document_draft(result,provenance=provenance)))
        sec=out.sections[0]
        for h, label in [(sec.header,'Фирменный колонтитул Маяк'),(sec.first_page_header,'Фирменный первый лист'),(sec.even_page_header,'Фирменный чётный лист')]:
            lines=[p.text for p in h.paragraphs]
            self.assertIn(label,lines)
            self.assertEqual(lines.count('ЧЕРНОВИК · для проверки'),1)
            self.assertEqual(lines.count(provenance),1)
            self.assertNotIn('[НЕ ПРОВЕРЕНО]','\n'.join(lines))

if __name__=='__main__':
    unittest.main()
