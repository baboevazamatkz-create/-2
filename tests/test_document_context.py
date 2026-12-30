import tempfile,unittest,os
from pathlib import Path
from unittest.mock import patch
from server import document_context as dc,grounded_answer

class Passage(unittest.TestCase):
    def doc(self,texts):
        return {'id':'d','name':'Документ.pdf','revision':'r1','version':1,'kind':'other','scope':'project','status':'confirmed','lines':[{'ref':f'Стр. 5 · {i+1}','text':v} for i,v in enumerate(texts)]}

    def test_heading_expands_full_clause_and_stops_next_number(self):
        d=self.doc(['3. Порядок доступа','3.1. Посещение разрешается после письменного','указания ответственного лица и регистрации в журнале.','3.2. Подъезд закрыт для автомобилей.'])
        rows=dc.rows_for(d,'Стр. 5 · 1','3. Порядок доступа')
        self.assertEqual([r['ref'] for r in rows],['Стр. 5 · 1','Стр. 5 · 2','Стр. 5 · 3'])
        self.assertNotIn('автомобилей',dc._group(d,rows)['text'])
        self.assertTrue(grounded_answer.prepare([dc._group(d,rows)]))

    def test_generic_unknown_topic_and_wrapped_answer(self):
        d=self.doc(['6. Отдельные обязанности','6.1. Владелец контейнеров организует возврат','в течение двух рабочих смен.','6.2. Стоимость доставки указывается отдельно.'])
        for ref,t in [('Стр. 5 · 2','Владелец контейнеров'),('Стр. 5 · 3','двух рабочих смен')]:
            rows=dc.rows_for(d,ref,t)
            self.assertEqual(len(rows),2)
            self.assertIn('возврат',dc._group(d,rows)['text'])

    def test_never_cross_page_or_table(self):
        d=self.doc(['5. Хранение груза','Неподходящее сведение.'])
        d['lines'][1]['ref']='Стр. 6 · 1'
        self.assertFalse(dc.rows_for(d,'Стр. 5 · 1','5. Хранение груза'))
        d['lines']=[{'ref':'Таблица 1 · 2','text':'10 кг'},{'ref':'Таблица 1 · 3','text':'100 кг'}]
        self.assertEqual(len(dc.rows_for(d,'Таблица 1 · 2','10 кг')),1)

    def test_no_title_only_or_truncated_qualifier(self):
        d=self.doc(['7. Условия перевозки'])
        self.assertFalse(dc.rows_for(d,'Стр. 5 · 1','7. Условия перевозки'))
        d=self.doc(['Начало длинного условия']+['продолжение без конца']*15)
        self.assertFalse(dc.rows_for(d,'Стр. 5 · 1','Начало длинного условия'))

    def test_table_keeps_only_explicit_parser_context(self):
        d=self.doc([])
        row={'ref':'Таблица 1 · строка 4','text':'Крепление | 21 | 7',
             'context':[{'ref':'Таблица 1 · строка 2 · ячейка 2','text':'Количество','relation':'column-header'},
                        {'ref':'Таблица 1 · строка 2 · ячейка 3','text':'Резерв','relation':'column-header'}]}
        d['lines']=[row,{'ref':'Таблица 2 · строка 4','text':'Другой раздел | 999'}]
        group=dc._group(d,dc.rows_for(d,row['ref'],row['text']))
        self.assertEqual([r['text'] for r in group['sources']],['Количество','Резерв',row['text']])
        self.assertNotIn('999',group['text'])
        self.assertTrue(grounded_answer.prepare([group]))

    def test_literal_catalogue_scope_and_revision(self):
        d=self.doc(['2. Комплектность','Передаются три отдельных комплекта документов.'])
        rows=dc.rows_for(d,'Стр. 5 · 1','2. Комплектность')
        g=dc._group(d,rows)
        self.assertEqual(g['sources'][0]['revision'],'r1')
        self.assertEqual(len(g['sources']),2)
        v=grounded_answer.validate(grounded_answer.prepare([g]),'{"status":"answer","evidence":["e1"],"answer":"[e1]"}')
        self.assertIn('три отдельных комплекта',v['answer'])
        self.assertFalse(grounded_answer.validate(grounded_answer.prepare([g]),'{"status":"answer","evidence":["e1"],"answer":"четыре комплекта [e1]"}'))

if __name__=='__main__': unittest.main()
