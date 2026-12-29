import io
import unittest
from docx import Document
from test_shared_library import project,session,upload
from test_pending_typed_blank import offer,aosr,word


class NativeTypedHoldout(unittest.TestCase):
    def check(self, source, old, kind, query, part, confirm, safe=False):
        d=Document(io.BytesIO(source))
        if part=='footer':
            d.sections[0].footer.paragraphs[0].text=old
        elif part=='table':
            d.add_table(rows=1,cols=1).cell(0,0).text=old
        else:
            d.add_paragraph(old)
        b=io.BytesIO();d.save(b);raw=b.getvalue()
        c=session();p=project(c,'Объект holdout')
        doc=upload(c,p,'Форма объекта.docx',raw,'organization','company',kind,confirm=confirm)
        res=c.post(p+'/command',json={'query':query,'automatic':True}).raise_for_status().json()
        if safe:
            self.assertTrue(res['project']['drafts'],res['result'])
        if res['project']['drafts']:
            draft=res['project']['drafts'][-1]
            if safe:
                self.assertTrue(draft.get('artifact'),draft.get('warnings'))
            if draft.get('artifact'):
                r=c.get(p+'/orders/'+draft['id']+'/word')
                if safe:
                    self.assertEqual(r.status_code,200)
                if r.status_code==200:
                    out=Document(io.BytesIO(r.content))
                    all_text='\n'.join([p.text for p in out.paragraphs]+[c.text for t in out.tables for row in t.rows for c in row.cells]+[p.text for s in out.sections for p in s.header.paragraphs+s.footer.paragraphs])
                    self.assertIn(old,all_text) if safe else self.assertNotIn(old,all_text)
                else:
                    self.assertEqual(r.status_code,409)
        self.assertEqual(c.get(p+'/docs/'+doc['id']+'/file').content,raw)

    def test_confirmed_offer_old_values(self):
        for part in ('table','footer'):
            with self.subTest(part=part):
                self.check(offer(),'Итого с НДС: 715849 руб.','offer_form','Подготовь коммерческое предложение на штукатурку стен',part,True)

    def test_confirmed_aosr_old_values(self):
        for part in ('table','footer'):
            with self.subTest(part=part):
                self.check(aosr(),'Объём фактически выполненных работ: 715849 м³','aosr_form','Подготовь АОСР на монтаж стальной опоры',part,True)

    def test_confirmed_act_old_value(self):
        raw=word('Акт приёмки выполненных работ','Объект: {{Объект}}','Работы: {{Работы}}','Подписант: {{Подписант}}')
        self.check(raw,'Объём фактически выполненных работ: 715849 м³','act_form','Подготовь акт приёмки выполненных работ по монтажу стальной опоры','footer',True)

    def test_clean_confirmed_aosr_stays_native(self):
        self.check(aosr(),'Форма утверждена приказом от 12.10.2022','aosr_form','Подготовь АОСР на монтаж стальной опоры','footer',True,safe=True)

    def test_clean_confirmed_offer_stays_native(self):
        self.check(offer(),'Цены указаны с учетом НДС','offer_form','Подготовь коммерческое предложение на штукатурку стен','footer',True,safe=True)

    def test_direct_typed_gates_split_and_date_but_keeps_normative_caption(self):
        from fastapi import HTTPException
        from server.draft_privacy import verify_direct_typed
        d=Document()
        d.add_paragraph('Форма утверждена приказом от 12.10.2022')
        d.add_paragraph('Дата работ: {{Дата работ}}')
        b=io.BytesIO();d.save(b)
        verify_direct_typed(b.getvalue())
        for old in ('Дата начала работ 12.10.2022','Работы: Монтаж старой трассы','Заказчик: Старое предприятие'):
            with self.subTest(old=old):
                d=Document(io.BytesIO(b.getvalue()));d.add_paragraph(old)
                buf=io.BytesIO();d.save(buf)
                with self.assertRaises(HTTPException) as e:
                    verify_direct_typed(buf.getvalue())
                self.assertEqual(e.exception.status_code,409)
        d=Document(io.BytesIO(b.getvalue()))
        row=d.add_table(rows=1,cols=2).rows[0]
        row.cells[0].text='Количество';row.cells[1].text='715849'
        buf=io.BytesIO();d.save(buf)
        with self.assertRaises(HTTPException) as e:
            verify_direct_typed(buf.getvalue())
        self.assertEqual(e.exception.status_code,409)


if __name__=='__main__':
    unittest.main()
