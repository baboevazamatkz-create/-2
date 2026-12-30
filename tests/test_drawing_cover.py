"""Independent title-cover code matching, no work/filename inference."""
import unittest
from server import drawing_cover as dc
from test_technical_pages import doc,graph


def cover(key, code='EL-4501-04', title='Наружное освещение', **kwargs):
    lines=[(1,'Рабочая документация'),(1,code),(1,title)]
    return doc(key,lines,**kwargs)


class CoverCode(unittest.TestCase):
    def test_project_code_natural_question_uses_original_not_filename(self):
        d=cover("a",name="EL-4501-99.pdf")
        r=dc.lookup(graph("Какой шифр проекта в рабочем чертеже EL-4501-99.pdf?",(d,)))
        self.assertEqual(r[0],"answer")
        self.assertIn("EL-4501-04",r[1])
        self.assertNotIn("EL-4501-99",r[1])

    def test_literal_cover_code_and_inflected_title(self):
        d=cover('native',status='review',name='Чужой код 1988-А.pdf')
        r=dc.lookup(graph('Какой шифр чертежа наружного освещения?',pending=(d,)))
        self.assertEqual(r[0],'answer');self.assertIn('EL-4501-04',r[1]);self.assertNotIn('1988-А',r[1])
        self.assertEqual([s['ref'] for s in r[2]],['Стр. 1 · 2','Стр. 1 · 3'])
        self.assertEqual([s['text'] for s in r[2]],['EL-4501-04','Наружное освещение'])
        self.assertTrue(all(s['provisional'] for s in r[2]))

    def test_ambiguity_same_title_two_docs_or_different_cover_revisions(self):
        a=cover('a');b=cover('b','KJ-2007-31')
        r=dc.lookup(graph('Шифр чертежа наружного освещения',(a,b)))
        self.assertEqual(r[0],'clarify');self.assertEqual({s['doc'] for s in r[2]},{'a','b'})
        self.assertNotIn('EL-4501-04',r[1])
        b['replaces']='a'
        r=dc.lookup(graph('Шифр чертежа наружного освещения',(a,b)))
        self.assertIn('KJ-2007-31',r[1]);self.assertEqual({s['doc'] for s in r[2]},{'b'})
        self.assertEqual(dc.lookup(graph('Шифр чертежа',(a,cover('c',title='Другой раздел'))))[0],'clarify')

    def test_uncertain_or_nonadjacent_or_reference_only_never_proves_code(self):
        a=cover('a');a['uncertain']=['Стр. 1 · 2']
        b=doc('b',[(1,'Рабочая документация'),(1,'EL-4501-04'),(2,'Наружное освещение')])
        c=doc('c',[(1,'Рабочая документация'),(3,'EL-4501-04'),(3,'Наружное освещение')])
        d=doc('d',[(1,'Рабочая документация'),(1,'Наружное освещение')],name='EL-4501-04.pdf')
        for candidate in (a,b,c,d):
            with self.subTest(key=candidate['id']):
                r=dc.lookup(graph('Шифр чертежа наружного освещения',(candidate,)))
                self.assertEqual(r[0],'clarify');self.assertNotIn('EL-4501-04',r[1]);self.assertEqual(r[2],[])
        self.assertIsNone(dc.lookup(graph('Шифр чертежа наружного освещения',(cover('x',scope='knowledge'),))))
        self.assertIsNone(dc.lookup(graph('Номер чертежа для узла Р-91',(cover('x'),))))
        self.assertIsNone(dc.lookup(graph('Какой чертеж и лист для узла Р-91',(cover('x'),))))

    def test_explicit_filename_nominates_source_not_identifier(self):
        a=cover('a',name='А-91.pdf');b=cover('b','KJ-2007-31',name='Б-82.pdf')
        r=dc.lookup(graph('Шифр чертежа файла «Б-82.pdf»',(a,b)))
        self.assertEqual(r[0],'answer');self.assertIn('KJ-2007-31',r[1]);self.assertNotIn('Б-82',r[1])
        self.assertEqual({s['doc'] for s in r[2]},{'b'})
        r=dc.lookup(graph('Шифр чертежа файла «Нет-94.pdf»',(a,b)))
        self.assertEqual(r[0],'clarify');self.assertEqual(r[2],[])


def native_pdf():
    # Native visible text; no image conversion or Office process.
    text=b'BT /F1 24 Tf 100 600 Td (Working documentation) Tj 0 -60 Td (PL-7291-DR) Tj 0 -50 Td (Storm drainage) Tj ET'
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
             b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 750] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
             b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',b'<< /Length '+str(len(text)).encode()+b' >>\nstream\n'+text+b'\nendstream']
    out=bytearray(b'%PDF-1.4\n'); offsets=[0]
    for i,obj in enumerate(objects,1):
        offsets.append(len(out));out.extend(f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n')
    xref=len(out);out.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:out.extend(f'{offset:010} 00000 n \n'.encode())
    out.extend(f'trailer\n<< /Root 1 0 R /Size {len(offsets)} >>\nstartxref\n{xref}\n%%EOF'.encode())
    return bytes(out)


class API(unittest.TestCase):
    def test_actual_command_native_title_and_exact_original_refs(self):
        from test_shared_library import session,project,upload
        c=session();p=project(c,'Cover-code holdout');raw=native_pdf()
        d=upload(c,p,'Рабочая документация OTHER-520.pdf',raw,'project','site','design',confirm=False)
        url=p+'/docs/'+d['id']
        r=c.post(p+'/command',json={'query':'Какой шифр чертежа Storm drainage?','automatic':True}).raise_for_status().json()['result']
        self.assertEqual(r['kind'],'answer');self.assertIn('PL-7291-DR',r['answer']);self.assertNotIn('OTHER-520',r['answer'])
        self.assertEqual(r['method'],'Локально · шифр титульного листа')
        self.assertEqual({s['text'] for s in r['sources']},{'PL-7291-DR','Storm drainage'})
        self.assertTrue(all(s['ref'] in {l['ref'] for l in d['lines']} for s in r['sources']))
        self.assertTrue(all(s['provisional'] for s in r['sources']))
        self.assertEqual(c.get(url+'/file').raise_for_status().content,raw)
        self.assertEqual(c.get(url).raise_for_status().json(),d)


if __name__=='__main__':
    unittest.main()
