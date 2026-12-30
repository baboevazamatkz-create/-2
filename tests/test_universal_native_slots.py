"""Model-independent physical fill checks on independently named Word forms."""
import io
import unittest
from zipfile import ZipFile

from docx import Document
from fastapi import HTTPException

from server import forms
from server.artifacts import mark_document_draft
from server.extraction import ALIASES


def raw(doc):
    out=io.BytesIO(); doc.save(out); return out.getvalue()


def inspect(doc):
    data=raw(doc)
    _,slots=forms.inspect_word(data,ALIASES)
    return data,[slot for slot in slots if slot['key']]


class UniversalNativeSlots(unittest.TestCase):
    def test_independent_inline_fields_in_letter_act_order(self):
        # Distinct form names and coordinates; no fixture-specific parser.
        for title,labels,values,placement in (
            ('Уведомление о поставке','Объект: ____ Договор №: ____ Дата: ____',{'Объект':'Склад № 9','Договор':'П-905','Дата':'17.04.2031'},'header'),
            ('Акт проверки опор','Работа: ____ Объем: ____ Материал: ____',{'Работа':'Контроль анкеров','Объём':'5 м³','Материал':'Сталь С245'},'table'),
            ('Приказ о комиссионной проверке','Дата: ____ Объект: ____ Подписант: ____',{'Дата':'19.05.2031','Объект':'Установка Б-7','Подписант':'Петров И. М.'},'body'),
        ):
            with self.subTest(title=title):
                d=Document(); d.add_paragraph(title)
                if placement=='header': p=d.sections[0].header.paragraphs[0]
                elif placement=='table': p=d.add_table(rows=1,cols=1).cell(0,0).paragraphs[0]
                else: p=d.add_paragraph()
                # First marker split between styled runs.
                start=labels.index('____')
                p.add_run(labels[:start+2]).bold=True
                p.add_run(labels[start+2:])
                source,slots=inspect(d)
                expected_keys=[forms.alias_key(k,ALIASES) for k in values]
                self.assertEqual([s['key'] for s in slots],expected_keys,(title,slots))
                fields={forms.alias_key(k,ALIASES):{'value':v} for k,v in values.items()}
                proof={}
                result=forms.render(source,fields,slots,receipt=proof)
                marked=mark_document_draft(result)
                forms.verify_slot_receipt(marked,proof)
                self.assertEqual(len(proof),1)
                content=next(iter(proof.values()))[0]
                for v in values.values(): self.assertIn(v,content)
                self.assertNotIn('____',content)
                # ZIP timestamps vary; every immutable original member is identical.
                with ZipFile(io.BytesIO(raw(d))) as after, ZipFile(io.BytesIO(source)) as before:
                    self.assertEqual({n:after.read(n) for n in after.namelist()},
                                     {n:before.read(n) for n in before.namelist()})
    def test_missing_and_duplicate_values_are_verified_at_exact_position(self):
        d=Document(); d.add_paragraph('Акт осмотра')
        d.add_paragraph('Справочная копия: У-66')
        d.add_paragraph('Договор: ____ Объект: ____')
        d.add_paragraph('Заказчик: ____')
        data,slots=inspect(d); proof={}
        values={'Договор':{'value':'У-66'},'Объект':None,'Заказчик':{'value':'ООО Север'}}
        result=forms.render(data,values,slots,blank_missing={'Объект'},receipt=proof)
        self.assertEqual(len(proof),2)
        out=Document(io.BytesIO(result)); self.assertEqual(out.paragraphs[2].text,'Договор: У-66 Объект: ')
        for bad in ('Договор: ____ Объект: ','Договор: У-66 Объект: старый объект'):
            tampered=Document(io.BytesIO(result));tampered.paragraphs[2].text=bad
            with self.assertRaises(HTTPException): forms.verify_slot_receipt(raw(tampered),proof)
        # No known key may be inferred from an arbitrary paragraph suffix.
        d=Document();d.add_paragraph('Уточнить, где расположен объект: ____')
        _,s=inspect(d); self.assertFalse(s)
    def test_multiline_and_empty_table_field_with_duplicate_or_overlapping_plan(self):
        d=Document(); d.add_paragraph('Протокол')
        d.add_paragraph('Текст письма: {{Текст письма}}')
        row=d.add_table(rows=1,cols=2).rows[0]
        row.cells[0].text='Номер договора №'; row.cells[1].text=''
        data,slots=inspect(d);proof={}
        self.assertEqual([s['key'] for s in slots],['Текст письма','Договор'])
        result=forms.render(data,{'Текст письма':{'value':'Первая строка\nВторая строка'},'Договор':{'value':'Д-912'}},slots,receipt=proof)
        doc=Document(io.BytesIO(result))
        self.assertEqual(doc.paragraphs[1].text,'Текст письма: Первая строка\nВторая строка')
        self.assertEqual(doc.tables[0].cell(0,1).text,'Д-912')
        for broken in ('Текст письма: Первая строкаВторая строка','Текст письма: Первая\n строкаВторая строка'):
            doc.paragraphs[1].text=broken
            with self.assertRaises(HTTPException): forms.verify_slot_receipt(raw(doc),proof)
        with self.assertRaises(HTTPException): forms.render(data,{},slots+[slots[0]])
