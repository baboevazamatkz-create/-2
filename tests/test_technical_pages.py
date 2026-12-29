"""Exact page targeting is a provisional read-only search, never a fact writer."""
import shutil
import unittest
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import patch

from server import technical_pages as tp
from server.extraction import DATA

OCR=bool(shutil.which('tesseract') and (DATA/'rus.traineddata').is_file())


def doc(key,lines,kind='design',scope='project',status='confirmed',name=None,shared=False):
    return dict(id=key,name=name or key+'.pdf',version=1,revision='rev-'+key,digest='hash-'+key,
                kind=kind,scope=scope,status=status,shared=shared,blocks=['site'],facts=[],
                lines=[{'ref':f'Стр. {page} · {n}','text':text} for n,(page,text) in enumerate(lines,1)],
                pdf_coverage={'total':40,'completed':40,'incomplete':[]},warnings=[])


def graph(query,docs=(),pending=(),blocked=False,conflicts=()):
    return SimpleNamespace(query=query,docs=list(docs),pending=list(pending),blocked=blocked,conflicts=list(conflicts),
        site='site',company='company',blocks={'site':{'name':'Фиктивная станция'}},p={'id':'p','docs':list(docs)+list(pending)},rows=lambda *k:[])


class Selection(unittest.TestCase):
    def test_exact_mark_and_title_unique_physical_page(self):
        d=doc('drawing',[(2,'План Ф2'),(7,'Разрез Ф2'),(13,'Спецификация к Ф2'),(16,'Спецификация Ф20'),(18,'Specification F2')])
        chosen=tp.select(graph('Сколько бетона для фундамента Ф2 по чертежу?',(d,)))
        self.assertEqual(chosen.state,'selected');self.assertEqual(chosen.targets[0].page,13)
        self.assertTrue(chosen.targets[0].title_match);self.assertEqual(chosen.targets[0].anchor,'Стр. 13 · 3')
        self.assertTrue(tp.contains_mark('Спецификация Ф2.', 'ф2'))
        for wrong in ('Ф20','Ф2-1','Ф2.1','F2','Ф-2'):
            self.assertFalse(tp.contains_mark(wrong,'ф2'),wrong)

    def test_multiple_title_pages_and_missing_exact_mark_are_not_guesses(self):
        d=doc('drawing',[(9,'Спецификация Фм3'),(16,'Спецификация Фм3'),(17,'Спецификация Фм30')])
        found=tp.select(graph('Объем материалов для марки Фм3',(d,)))
        self.assertEqual(found.state,'ambiguous');self.assertEqual([t.page for t in found.targets],[9,16])
        missing=tp.select(graph('Объем материалов для марки Фм4',(d,)))
        self.assertEqual(missing.state,'missing');self.assertEqual(missing.targets,())
        self.assertIn('не подставлено',missing.reason)

    def test_source_kind_and_document_scope_no_planned_actual_mix(self):
        d=doc('plan',[(3,'Спецификация К7')]);a=doc('actual',[(8,'Ведомость К7')],kind='scheme')
        k=doc('rules',[(10,'Спецификация К7')],scope='knowledge');s=doc('shared',[(11,'Спецификация К7')],shared=True)
        p=doc('pending',[(4,'Спецификация К7')],status='review',kind='estimate')
        g=graph('Объем материалов марки К7 по факту',(d,a,k,s),(p,))
        self.assertEqual(tp.select(g).targets[0].doc,'actual')
        with patch.object(tp.quantities,'requested_volume',return_value=('проектный объем',[{'doc':'plan'}])):
            self.assertEqual(tp.select(g).targets[0].doc,'actual')
        g.query='Объем материалов марки К7 по чертежу'
        self.assertEqual(tp.select(g).targets[0].doc,'plan')
        g.query='Объем материалов марки К7 по смете'
        self.assertEqual(tp.select(g).targets[0].doc,'pending')
        g.query='Сравни проектный и фактический объем материалов К7'
        self.assertIsNone(tp.select(g))
        self.assertIsNone(tp.select(graph('Объем материалов К7',(d,),blocked=True)))
        self.assertIsNone(tp.select(graph('Объем материалов К7',(d,),conflicts=('конфликт',))))

    def test_named_pdf_and_explicit_physical_page_not_sheet_number(self):
        a=doc('A',[(5,'Спецификация Q8')],name='Рабочий А.pdf');b=doc('B',[(7,'Specification Q8')],name='Рабочий Б.pdf')
        g=graph('Прочитай таблицу на странице 7 файла «Рабочий Б.pdf»',(a,b))
        self.assertEqual(tp.select(g).targets[0].doc,'B');self.assertEqual(tp.select(g).targets[0].page,7)
        g.query='Прочитай таблицу на листе 7 файла «Рабочий Б.pdf»';self.assertIsNone(tp.select(g))
        g.query='Прочитай таблицу на странице 7 файла «Неизвестный.pdf»';self.assertEqual(tp.select(g).state,'missing')
        g.query='Прочитай таблицу на странице 7';self.assertEqual(tp.select(g).state,'ambiguous')
        g.query='Объём материалов Q8 из Рабочий А.pdf';self.assertEqual(tp.select(g).targets[0].page,5)

    def test_explicit_physical_page_can_be_read_without_proving_missing_mark(self):
        a=doc('A',[(3,'Спецификация Х81'),(5,'Рисунок нечитабельный')],name='Узел А.pdf')
        b=doc('B',[(5,'План Х810')],name='Узел Б.pdf')
        q='Сколько песка для узла Х82 на странице 5 файла «Узел А.pdf»?'
        selection=tp.select(graph(q,(a,b)))
        self.assertEqual(selection.state,'selected')
        self.assertEqual((selection.targets[0].doc,selection.targets[0].page),('A',5))
        self.assertFalse(selection.targets[0].mark_match)
        self.assertIn('не найдена в основном OCR',selection.reason)
        answer,sources=tp.render(selection,q,stub_inspection(b'raw',5))
        self.assertIn('не подтверждена',answer)
        self.assertNotIn('Совпадение марки',answer)
        self.assertTrue(all(s['doc']=='A' and s['provisional'] and s['visualInspection'] for s in sources))
        self.assertEqual(tp.select(graph('Сколько песка для узла Х82 на странице 5?',(a,b))).state,'ambiguous')
        self.assertEqual(tp.select(graph('Сколько песка для узла Х82?',(a,))).state,'missing')
        self.assertEqual(tp.select(graph('Сколько песка для узла Х82 на странице 41 файла «Узел А.pdf»?',(a,b))).state,'missing')

    def test_material_class_units_multiple_members_and_bounded_scan(self):
        self.assertEqual(tp.mark_tokens('Объем бетона класса В25, м3'),[])
        self.assertEqual(tp.mark_tokens('Объём материала марки конструкции В25'),['в25'])
        d=doc('q',[(5,'Спецификация Р-71'),(6,'Спецификация Р-72')])
        self.assertEqual(tp.select(graph('Объем Р-71 и Р-72',(d,))).state,'ambiguous')
        with patch.object(tp,'MAX_SCAN_LINES',1):
            self.assertEqual(tp.select(graph('Объем Р-71',(d,))).state,'limit')
        self.assertIsNone(tp.select(graph('Сколько стоит монтаж Р-71',(d,))))
        self.assertIsNone(tp.select(graph('Какое качество бетона В25',(d,))))

    def test_approved_quantity_and_conflict_answer_have_priority(self):
        d=doc('drawing',[(13,'Спецификация П17')]);g=graph('Сколько материала марки П17',(d,))
        for answer in ('Подтвержденный объем','Есть конфликт объема'):
            with patch.object(tp.quantities,'requested_volume',return_value=(answer,[{'doc':'drawing'}])):
                self.assertIsNone(tp.select(g))
                g.query='Покажи таблицу спецификации П17';self.assertEqual(tp.select(g).state,'selected')
                g.query='Сколько материала марки П17'

    def test_linked_drawing_reference_priority_without_weakening_visual_requests(self):
        d=doc('drawing',[(7,'Спецификация Р-71'),(8,'Спецификация Р-72')])
        g=graph('Какой чертёж и лист для Р-71?',(d,))
        for answer in (('Чертёж — КЖ-71\nЛист — 7',[{'doc':'drawing'}]),
                       ('Чертёж — нет подтверждения\nЛист — нет подтверждения',[])):
            with patch.object(tp.matching,'linked_answer',return_value=answer):
                self.assertIsNone(tp.select(g))
                g.query='Подскажи номер чертежа и лист для Р-71'
                self.assertIsNone(tp.select(g))
                g.query='Какой чертёж и лист для Р-71?'
        with patch.object(tp.matching,'linked_answer',return_value=None):
            self.assertEqual(tp.select(g).state,'selected')
            g.query='Какой чертёж и лист для Р-73?'
            self.assertEqual(tp.select(g).state,'missing')
        with patch.object(tp.matching,'linked_answer',return_value=('Чертёж — КЖ-71',[{'doc':'drawing'}])) as linked:
            for query in ('Прочитай таблицу на странице 7 файла «drawing.pdf»',
                          'Какой чертёж и лист для Р-71, покажи таблицу',
                          'Сколько материала Р-71 по чертежу',
                          'Какая отметка по чертежу Р-71'):
                g.query=query
                self.assertEqual(tp.select(g).targets[0].page,7,query)
            linked.assert_not_called()

    def test_alternate_visual_band_keeps_raw_decimal_candidate(self):
        primary=[{'text':'Спецификация Р-71','bbox':[0,0,100,10]},
                 {'text':'Бетон В25 294','bbox':[0,100,120,110]}]
        alternate=[{'text':f'посторонняя строка {n}','bbox':[0,n*5,50,n*5+3]} for n in range(15)]
        alternate += [{'text':'Бетон','bbox':[0,100,20,110]}, {'text':'29,4','bbox':[80,101,100,109]}, {'text':'0,18','bbox':[80,121,100,129]}]
        selected=tp.alternate_preview(alternate,primary,{'бетон'},4)
        self.assertIn('29,4',[r['text'] for r in selected]);self.assertIn('Бетон',[r['text'] for r in selected])
        # Keep the raw number unbound: no inferred qty/unit cell fields.
        self.assertTrue(all(set(r)=={'text','bbox'} for r in selected))

    def test_results_separate_regions_and_alternate_lines_no_context_claim(self):
        d=doc('drawing',[(7,'Спецификация T12')]);selection=tp.select(graph('Сколько материалов марки T12',(d,)))
        inspection=dict(tables=[{'ref':'Стр. 7 · визуальная область 1','mode':'region','rows':[
                  {'ref':'Стр. 7 · визуальная область 1 · OCR-строка 1','text':'Спецификация T12','status':'unverified'},
                  {'ref':'Стр. 7 · визуальная область 1 · OCR-строка 2','text':'Труба 12,4','status':'unverified'}],
                  'alternate_rows':[{'ref':'Стр. 7 · визуальная область 1 · повторная OCR-строка 2','text':'124','status':'unverified'}]},
                {'ref':'Стр. 7 · визуальная область 2','mode':'region','rows':[
                  {'ref':'Стр. 7 · визуальная область 2 · OCR-строка 1','text':'Труба 0,21','status':'unverified'}]}],warnings=[])
        answer,sources=tp.render(selection,'Сколько материалов марки T12',inspection)
        self.assertIn('12,4',answer);self.assertIn('124',answer);self.assertIn('0,21',answer)
        self.assertIn('не доказывает принадлежность соседней таблицы',answer)
        self.assertIn('не являются подтверждёнными количествами',answer)
        self.assertTrue(all(s['provisional'] and s['visualInspection'] and s['sourceStatus']=='confirmed' for s in sources))
        self.assertEqual({s['ref'].split(' · ')[1] for s in sources},{'визуальная область 1','визуальная область 2'})


def multipage_pdf(mark='K7',variant='42.6'):
    """Independent synthetic drawing with repeated mark on a diagram, exact
    title on physical page 2, and longer mark on page 3. Native PDF text
    provides exact page routing; region OCR is a separate read-only worker.
    """
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R 5 0 R 7 0 R] /Count 3 >>']
    for n,(title,qty) in enumerate(((f'Plan {mark}','98.7'),(f'Specification {mark}',variant),(f'Specification {mark}0','0.25'))):
        page_id=3+n*2;objects.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1000 750] /Resources << /Font << /F1 9 0 R >> >> /Contents {page_id+1} 0 R >>'.encode())
        xs=[70,450,620,870];ys=[270,350,430,510]
        commands=['0 G 0 g 1.4 w',f'BT /F1 25 Tf 85 555 Td ({title}) Tj ET']
        for x in xs:commands.append(f'{x} {ys[0]} m {x} {ys[-1]} l S')
        for y in ys:commands.append(f'{xs[0]} {y} m {xs[-1]} {y} l S')
        for i,row in enumerate([['Material','Unit','Qty'],['Pipe','m',qty],['Steel','kg','37.8']]):
            for j,value in enumerate(row):commands.append(f'BT /F1 24 Tf {xs[j]+18} {ys[-1]-50-i*80} Td ({value}) Tj ET')
        stream='\n'.join(commands).encode();objects.append(b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream')
    objects.append(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')
    out=bytearray(b'%PDF-1.4\n');offsets=[0]
    for n,o in enumerate(objects,1):offsets.append(len(out));out.extend(f'{n} 0 obj\n'.encode()+o+b'\nendobj\n')
    xref=len(out);out.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:out.extend(f'{offset:010} 00000 n \n'.encode())
    out.extend(f'trailer\n<< /Root 1 0 R /Size {len(offsets)} >>\nstartxref\n{xref}\n%%EOF'.encode())
    return bytes(out)


def stub_inspection(raw,page):
    return dict(page=page,source_sha256=sha256(raw).hexdigest(),status='unverified',warnings=[],tables=[
        {'ref':f'Стр. {page} · визуальная область 1','mode':'region','rows':[{'ref':f'Стр. {page} · визуальная область 1 · OCR-строка 1','text':'Труба 42,6','status':'unverified'}]}])


class API(unittest.TestCase):
    def setUp(self):
        from test_shared_library import session,project,upload
        self.c=session();self.p=project(self.c,'Тестовая площадка')
        self.raw=multipage_pdf();self.doc=upload(self.c,self.p,'Рабочая документация.pdf',self.raw,'project','site','design',confirm=False)
        self.url=self.p+'/docs/'+self.doc['id'];self.query='Сколько материала марки K7 по чертежу?'

    def command(self,query=None):
        return self.c.post(self.p+'/command',json={'query':query or self.query,'automatic':True})

    def test_actual_command_path_unique_title_page_no_mutation_or_context(self):
        from server import pdf_tables
        with patch.object(pdf_tables,'inspect',side_effect=stub_inspection) as worker:
            ans=self.command().raise_for_status().json()
        worker.assert_called_once_with(self.raw,2)
        r=ans['result'];self.assertEqual(r['kind'],'clarify');self.assertEqual(r['method'],tp.METHOD);self.assertIsNone(r['context'])
        self.assertIn('физическая стр. 2',r['answer']);self.assertIn('42,6',r['answer']);self.assertNotIn('98.7',r['answer'])
        self.assertTrue(all(s['sourceStatus']=='review' and s['provisional'] for s in r['sources']))
        self.assertEqual(ans['project']['drafts'],[]);self.assertEqual(self.c.get(self.url).raise_for_status().json(),self.doc)
        self.assertEqual(self.c.get(self.url+'/file').raise_for_status().content,self.raw)

    def test_ambiguous_or_absent_mark_never_launches_worker(self):
        from test_shared_library import upload
        from server import pdf_tables
        upload(self.c,self.p,'Спецификация соседняя.pdf',multipage_pdf(variant='17.3'),'project','site','design',confirm=False)
        with patch.object(pdf_tables,'inspect') as worker:
            a=self.command().raise_for_status().json()['result']
            m=self.command('Сколько материала марки K8 по чертежу?').raise_for_status().json()['result']
        worker.assert_not_called();self.assertIn('нескольких',a['answer']);self.assertIn('не найдена',m['answer'])
        self.assertEqual(a['kind'],'clarify');self.assertEqual(len(a['sources']),2);self.assertEqual(m['sources'],[])

    def test_named_physical_page_with_missing_mark_reads_only_that_page(self):
        from server import pdf_tables
        with patch.object(pdf_tables,'inspect',side_effect=stub_inspection) as worker:
            r=self.command('Сколько материала марки K8 на странице 2 файла «Рабочая документация.pdf»?').raise_for_status().json()['result']
        worker.assert_called_once_with(self.raw,2)
        self.assertIn('не подтверждена',r['answer'])
        self.assertNotIn('Совпадение марки',r['answer'])
        self.assertIsNone(r['context']);self.assertTrue(all(s['provisional'] and s['visualInspection'] for s in r['sources']))
        self.assertEqual(self.c.get(self.url).raise_for_status().json(),self.doc)

    def test_confirmed_source_still_visual_provisional(self):
        from server import pdf_tables
        self.c.post(self.url+'/review',json={'status':'confirmed','version':self.doc['revision'],'facts':[],'kind':'design','scope':'project'}).raise_for_status()
        confirmed=self.c.get(self.url).raise_for_status().json()
        with patch.object(pdf_tables,'inspect',side_effect=stub_inspection):r=self.command().raise_for_status().json()['result']
        self.assertTrue(all(s['provisional'] and s['visualInspection'] and s['sourceStatus']=='confirmed' for s in r['sources']))
        self.assertIsNone(r['context']);self.assertEqual(self.c.get(self.url).raise_for_status().json(),confirmed)

    def test_source_change_during_worker_blocks_publication(self):
        from server import pdf_tables
        def changed(raw,page):
            self.c.post(self.url+'/review',json={'status':'rejected','version':self.doc['revision'],'facts':[]}).raise_for_status()
            return stub_inspection(raw,page)
        with patch.object(pdf_tables,'inspect',side_effect=changed):response=self.command()
        self.assertEqual(response.status_code,409,response.text);self.assertNotIn('42,6',response.text)
        self.assertEqual(self.c.get(self.url).raise_for_status().json()['status'],'rejected')

    def test_other_owner_and_non_search_do_not_inspect(self):
        from test_shared_library import session
        from server import pdf_tables
        other=session()
        with patch.object(pdf_tables,'inspect') as worker:
            forbidden=other.post(self.p+'/command',json={'query':self.query,'automatic':True})
            self.c.post(self.p+'/command',json={'query':'Составь АОСР для марки K7','automatic':True}).raise_for_status()
        worker.assert_not_called();self.assertIn(forbidden.status_code,(403,404))

    @unittest.skipUnless(OCR,'Local Russian OCR required')
    def test_real_page_selected_and_real_ocr_through_http(self):
        r=self.command().raise_for_status().json()['result']
        self.assertEqual(r['method'],tp.METHOD);self.assertIn('физическая стр. 2',r['answer'])
        self.assertTrue(r['sources']);self.assertTrue(all(s['ref'].startswith('Стр. 2') for s in r['sources']))
        self.assertTrue(all(s['provisional'] for s in r['sources']));self.assertIsNone(r['context'])
        self.assertRegex(r['answer'],r'42[.,]6')
        self.assertNotIn('98.7',r['answer']);self.assertEqual(self.c.get(self.url).raise_for_status().json(),self.doc)
