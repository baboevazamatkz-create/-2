"""Synthetic two-column recipient proof through actual HTTP/Word/ZIP."""
import io
import json
import unittest
from hashlib import sha256
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageFont

from server import forms, letter_addressee, letter_requisites as lr, party_names
import test_letter_addressee as helpers
from test_letter_image_brand import raster_letter
from test_contract_declared_aliases import LINES
from test_shared_library import session


def inn(base):
    return base+str(sum(a*b for a,b in zip(map(int,base),[2,4,10,3,5,9,4,6,8]))%11%10)


def ogrn(base):
    return base+str(int(base)%11%10)


RECIPIENT={
    "Место нахождения":"190000, г. Учебный, ул. Испытательная, д. 47, помещение 12",
    "Почтовый адрес":"190001, г. Учебный, проспект Проверки, дом 113, помещение 25",
    "ОГРН":ogrn("123450000012"),"ИНН":inn("770712345"),"КПП":"770701001",
}
OWN={"Место нахождения":"190002, г. Другой, ул. Другая, д. 18",
     "Почтовый адрес":"190003, г. Другой, ул. Своя, д. 3",
     "ОГРН":ogrn("123450000076"),"ИНН":inn("780812345"),"КПП":"780801001"}


def page(lines,start=75,step=60,size=(1600,2250),font_size=34):
    img=Image.new("RGB",size,"white");draw=ImageDraw.Draw(img)
    font=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",font_size)
    for i,line in enumerate(lines):
        draw.text((92,start+step*i),line,font=font,fill="black")
    return img


def columns_page(swap=False,conflicting=False,short=False,foreign=False,asymmetric=False):
    img=Image.new("RGB",(1600,2250),"white");draw=ImageDraw.Draw(img)
    font=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",24 if asymmetric else 27)
    left=["ООО «Северный Мост»" if short else "ООО «Вектор»","Место нахождения: 190000, г. Учебный,",
          "ул. Испытательная, д. 47, помещение 12",
          "Почтовый адрес: 190001, г. Учебный,",
          "проспект Проверки, дом 113, помещение 25",
          "Контакт: +7 999 000 00 00",
          "ОГРН "+RECIPIENT["ОГРН"],"ИНН "+RECIPIENT["ИНН"]+" / КПП "+RECIPIENT["КПП"],
          "р/с 00000000000000000001","Банк: АО «Третий Банк»",
          "Адрес: 190010, г. Банковский, ул. Чужая, д. 22",
          "ИНН "+OWN["ИНН"],"Подписант: СТАРОЕ ИМЯ"]
    right=["ООО «Тестовая Линия»","Место нахождения: 190002, г. Другой,",
           "ул. Другая, д. 18","Почтовый адрес: 190003, г. Другой,",
           "ул. Своя, д. 3","Контакт: +7 999 111 11 11",
           "ОГРН "+OWN["ОГРН"],"ИНН "+OWN["ИНН"]+" / КПП "+OWN["КПП"],
           "р/с 00000000000000000002","Банк: условный"]
    if conflicting:
        left.insert(1,"ООО «Тестовая Линия»")
    if foreign:
        left.insert(1,"ООО «Третья Сфера»")
    if swap:
        left,right=right,left
    for x,lines in [(104,left),(735 if asymmetric else 850,right)]:
        for i,line in enumerate(lines):
            draw.text((x,90+i*58),line,font=font,fill="black")
    if not asymmetric:
        draw.line((796,80,796,920),fill="black",width=2)
    return img


def scanned_contract(swap=False,conflicting=False,short=False,number=None,foreign=False,
                     heading="Адреса и банковские реквизиты",asymmetric=False):
    lines=helpers.PREAMBLE if short else LINES
    lines=[l.replace("Линия Света","Тестовая Линия") for l in lines]
    if number:
        lines[0]="ДОГОВОР СУБПОДРЯДА № "+number
    first=page(lines,step=62,font_size=34)
    second=page(["Продолжение условий договора","Условный порядок расчётов","Согласование исполнения","Права и обязанности сторон"],start=75)
    draw=ImageDraw.Draw(second);font=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",34)
    draw.text((92,1940),heading,font=font,fill="black")
    out=io.BytesIO();first.save(out,format="PDF",save_all=True,append_images=[second,columns_page(swap,conflicting,short,foreign,asymmetric)],resolution=160)
    return out.getvalue()


def rows(lines,x=100):
    return [{"text":v,"bbox":[x,44+i*32,x+400,64+i*32],"confidence":92.0,"clipped":False} for i,v in enumerate(lines)]


def party_data():
    text=" ".join(l.replace("Линия Света","Тестовая Линия") for l in LINES)
    return party_names.declared_parties(text)


class LetterRequisites(unittest.TestCase):
    fresh_root=helpers.LetterRecipient.fresh_root
    put_root=helpers.LetterRecipient.put_root
    ask=helpers.LetterRecipient.ask
    assert_slot=helpers.LetterRecipient.assert_slot

    def test_numbered_payment_heading_requires_unique_exact_complete_pages(self):
        def doc(heading, extra=(), incomplete=(), completed=3):
            return {"pdf_coverage":{"total":3,"completed":completed,"incomplete":list(incomplete)},
                    "lines":[{"ref":"Стр. 2 · 1","text":"Условия исполнения"},
                             {"ref":"Стр. 2 · 2","text":"Согласованный порядок"},
                             {"ref":"Стр. 2 · 3","text":"Права и обязанности"},
                             {"ref":"Стр. 2 · 4","text":heading},
                             {"ref":"Стр. 3 · 1","text":"ООО «Учебная организация»"},
                             *extra]}
        for heading in ("12, Адреса и платежные реквизиты Сторон",
                        "7.2. Адреса и платёжные реквизиты сторон:",
                        "8) Адреса и банковские реквизиты сторон",
                        "Адреса и платежные реквизиты"):
            with self.subTest(heading=heading):
                self.assertEqual(lr.section(doc(heading))["page"],3)
                self.assertIsNone(lr.section(doc(heading,incomplete=(2,))))
                self.assertIsNone(lr.section(doc(heading,incomplete=(3,))))
                self.assertIsNone(lr.section(doc(heading,completed=2)))
                self.assertIsNone(lr.section(doc(heading,extra=(
                    {"ref":"Стр. 1 · 1","text":"Адреса и банковские реквизиты"},))))
        for incidental in ("Согласованы адреса и платежные реквизиты сторон",
                           "Адреса и платежные реквизиты сторон приведены ниже",
                           "12, Адреса и платежные реквизиты сторон согласно приложению",
                           "12, Адреса и платёжныe реквизиты сторон",  # mixed alphabet
                           "12, Адрecа и платежные реквизиты сторон",
                           "12, Адреса и платежные реквизиты третьих лиц",
                           "12, Платежные реквизиты",
                           "12; Адреса и платежные реквизиты сторон"):
            with self.subTest(incidental=incidental):
                self.assertIsNone(lr.section(doc(incidental)))

    def test_adaptive_gutter_uses_blank_physical_gap_not_page_center(self):
        from server.letter_requisites_worker import column_regions
        image=columns_page(asymmetric=True)
        regions=column_regions(image)
        self.assertLess(regions["left"][2],regions["right"][0])
        self.assertLess(regions["right"][0],735,regions)
        self.assertGreater(regions["left"][2],670,regions)
        white=Image.new("RGB",(1600,2250),"white")
        default=column_regions(white)
        self.assertEqual(default["left"][2],792)
        self.assertEqual(default["right"][0],808)

    def test_single_ooo_prefix_confusable_requires_exact_other_pass(self):
        role="Подрядчик"
        own=["ООО «Вектор»","ИНН "+RECIPIENT["ИНН"]+" / КПП "+RECIPIENT["КПП"]]
        other=["ООО «Тестовая Линия»","ИНН "+OWN["ИНН"]]
        a=rows(own);b=rows(["000 «Вектор»",own[1]])
        data={"policy":"separate-party-columns-v2","page":3,"pageSize":[1200,1800],"pageDigest":"digest",
              "columns":{"left":{"region":[60,40,540,1206],"passes":{"6":a,"4":b}},
                         "right":{"region":[560,40,1140,1206],"passes":{"6":rows(other,700),"4":rows(other,700)}}}}
        self.assertEqual(lr.prove(data,party_data(),role)["fields"]["ИНН"]["value"],RECIPIENT["ИНН"])
        data["columns"]["left"]["passes"]["6"]=b
        self.assertIsNone(lr.prove(data,party_data(),role))
        data["columns"]["left"]["passes"]["6"]=a
        for bad in (rows(["000 «Вект0р»",own[1]]),rows(["00 «Вектор»",own[1]]),
                    [{**b[0],"clipped":True},b[1]]):
            data["columns"]["left"]["passes"]["4"]=bad
            self.assertIsNone(lr.prove(data,party_data(),role))
        data["columns"]["left"]["passes"]["4"]=b
        data["columns"]["right"]["region"][0]=500
        self.assertEqual(lr.prove_gate(data,party_data(),role)[1],"overlapping-or-invalid-column-regions")

    def test_checksum_labels_and_conflicting_values(self):
        for key in ("ИНН","КПП","ОГРН"):
            self.assertTrue(lr.positive_id(key,RECIPIENT[key]))
        self.assertFalse(lr.positive_id("ИНН",RECIPIENT["ИНН"][:-1]+str((int(RECIPIENT["ИНН"][-1])+1)%10)))
        self.assertFalse(lr.positive_id("ОГРН",RECIPIENT["ОГРН"][:-1]+str((int(RECIPIENT["ОГРН"][-1])+1)%10)))
        found=lr.field_rows(rows(["Место нахождения: 190000, г. Учебный,","ул. Испытательная, д. 47, помещение 12",
                                 "Контакт: +7 999 000 00 00","ОГРН "+RECIPIENT["ОГРН"],
                                 "ИНН "+RECIPIENT["ИНН"]+" / КПП "+RECIPIENT["КПП"],
                                 "р/с 00000000000000000001"]))
        self.assertEqual(found["Место нахождения"]["value"],RECIPIENT["Место нахождения"])
        self.assertEqual(found["ИНН"]["value"],RECIPIENT["ИНН"])
        self.assertEqual(found["КПП"]["value"],RECIPIENT["КПП"])
        self.assertNotIn("Контакт",found)
        conflict=lr.field_rows(rows(["ИНН "+RECIPIENT["ИНН"],
                                     "ИНН "+RECIPIENT["ИНН"][:-1]+str((int(RECIPIENT["ИНН"][-1])+1)%10)]))
        self.assertNotIn("ИНН",conflict)

    def test_separate_heading_roles_not_left_position_and_dual_pass_mismatch(self):
        role="Подрядчик"
        a=["ООО «Вектор»","ИНН "+RECIPIENT["ИНН"]+" / КПП "+RECIPIENT["КПП"],"ОГРН "+RECIPIENT["ОГРН"]]
        b=["ООО «Тестовая Линия»","ИНН "+OWN["ИНН"]+" / КПП "+OWN["КПП"]]
        # Reverse the actual columns. Position alone is not party proof.
        data={"policy":"separate-party-columns-v2","page":3,"pageSize":[1200,1800],"pageDigest":"digest",
              "columns":{"left":{"region":[60,40,594,1206],"passes":{"6":rows(b),"4":rows(b)}},
                         "right":{"region":[606,40,1140,1206],"passes":{"6":rows(a,700),"4":rows(a,700)}}}}
        proof=lr.prove(data,party_data(),role)
        self.assertEqual(proof["fields"]["ИНН"]["value"],RECIPIENT["ИНН"])
        self.assertEqual(proof["fields"]["ИНН"]["side"],"right")
        self.assertNotIn(OWN["ИНН"],json.dumps(proof))
        mismatch=a.copy();mismatch[1]="ИНН "+OWN["ИНН"]+" / КПП "+RECIPIENT["КПП"]
        data["columns"]["right"]["passes"]["4"]=rows(mismatch,700)
        proof=lr.prove(data,party_data(),role)
        self.assertNotIn("ИНН",proof["fields"])
        self.assertEqual(proof["fields"]["КПП"]["value"],RECIPIENT["КПП"])
        data["columns"]["right"]["passes"]["4"]=rows(["ООО «Тестовая Линия»",*a[1:]],700)
        self.assertIsNone(lr.prove(data,party_data(),role))

    def test_actual_pdf_columns_word_zip_and_revocation(self):
        if not helpers.extraction_ready():
            self.skipTest("Optional actual OCR resources unavailable")
        c=session();p=self.fresh_root(c)
        raw,_,_=raster_letter("Тестовая Линия")
        self.put_root(c,p,"Старое письмо.docx",raw,"organization")
        pdf=scanned_contract()
        contract=self.put_root(c,p,"Договор субподряда.pdf",pdf,"project")
        self.assertEqual(lr.section(contract)["page"],3,contract["lines"])
        self.assertIsNotNone(letter_addressee.pdf_preamble(contract),contract["lines"])
        d=self.ask(c,p,"Составь письмо на заказчика о согласовании допуска")
        candidate=d["letterAddressee"]["provisional"]
        self.assertIn("requisites",d["letterAddressee"],d["warnings"])
        data=d["letterAddressee"]["requisites"]
        self.assertEqual(data["doc"],contract["id"])
        self.assertEqual(data["sourceDigest"],sha256(pdf).hexdigest())
        self.assertEqual(data["ref"],"Стр. 3")
        fields=data["proof"]["fields"]
        self.assertEqual({k:v["value"] for k,v in fields.items()},RECIPIENT)
        self.assertTrue(all(v["side"]=="left" and v["provisional"] for v in fields.values()))
        self.assertTrue(all(set(v["passes"])=={"6","4"} for v in fields.values()))
        self.assertNotIn(OWN["ИНН"],json.dumps(data))
        self.assertNotIn(OWN["ОГРН"],json.dumps(data))
        self.assertNotIn("00000000000000000001",json.dumps(data))
        self.assertNotIn("СТАРОЕ ИМЯ",json.dumps(data))
        self.assertIsNone(d["fields"]["Адресат"])
        expected=letter_addressee.display(candidate)
        word=self.assert_slot(c,p,d,"Адресат",expected)
        self.assertNotIn(OWN["ИНН"]," ".join(forms.content(x) for x in helpers.contents(word)))
        with ZipFile(io.BytesIO(c.get(p+"/orders/"+d["id"]+"/package").raise_for_status().content)) as z:
            m=json.loads(z.read("manifest.json"))
            self.assertEqual(m["letterAddressee"]["requisites"],data)
            html=z.read("index.html").decode()
            self.assertIn(RECIPIENT["ИНН"],html)
            self.assertIn(RECIPIENT["Почтовый адрес"],html)
            self.assertNotIn(OWN["ИНН"],html)
            self.assertFalse(any(n.startswith("sources/") for n in z.namelist()))
        self.assertEqual(c.get(p+"/docs/"+contract["id"]+"/file").content,pdf)
        self.ask(c,p,"Составь письмо о другой теме")
        c.post(p+"/docs/"+contract["id"]+"/review",json={"status":"rejected","version":contract["revision"],"facts":[]}).raise_for_status()
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/word").status_code,409)
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/package").status_code,409)


    def test_actual_swapped_columns_compact_address_in_word_and_repeat_proof(self):
        if not helpers.extraction_ready():
            self.skipTest("Optional actual OCR resources unavailable")
        from unittest.mock import patch
        c=session();p=self.fresh_root(c)
        raw,_,_=raster_letter("Тестовая Линия")
        self.put_root(c,p,"Старое письмо иного вида.docx",raw,"organization")
        pdf=scanned_contract(swap=True,short=True,heading="12, Адреса и платёжные реквизиты сторон",asymmetric=True)
        self.put_root(c,p,"Договор.txt.pdf",pdf,"project")
        with patch.object(lr,"run_worker",wraps=lr.run_worker) as worker:
            d=self.ask(c,p,"Составь письмо на заказчика о проверке допуска")
            candidate=d["letterAddressee"]["provisional"]
            data=d["letterAddressee"]["requisites"]
            self.assertEqual(candidate["value"],"ООО «Северный Мост»")
            self.assertEqual(data["wordAddress"],"Почтовый адрес")
            self.assertTrue(all(f["side"]=="right" for f in data["proof"]["fields"].values()))
            self.assertEqual(worker.call_count,2)
            self.assert_slot(c,p,d,"Адресат","[НЕ ПРОВЕРЕНО] ООО «Северный Мост» (Подрядчик по договору) · Почтовый адрес: "+RECIPIENT["Почтовый адрес"])
            self.assertEqual(worker.call_count,2)

    def test_repeated_requisites_disagreement_leaves_name_only_draft(self):
        if not helpers.extraction_ready():
            self.skipTest("Optional actual OCR resources unavailable")
        from unittest.mock import patch
        c=session();p=self.fresh_root(c)
        raw,_,_=raster_letter("Тестовая Линия")
        self.put_root(c,p,"Письмо текущей формы.docx",raw,"organization")
        self.put_root(c,p,"Договор субподряда.pdf",scanned_contract(short=True,number="М-51"),"project")
        original=lr.extract_proof
        calls=[]
        def modified(raw,page,candidate):
            proof=original(raw,page,candidate)
            calls.append(proof)
            if proof and len(calls)>1:
                return {**proof,"pageDigest":"changed"}
            return proof
        with patch.object(lr,"extract_proof",side_effect=modified):
            d=self.ask(c,p,"Составь письмо заказчику о новом допуске")
            self.assertEqual(len(calls),2)
            self.assertTrue(calls[0])
            self.assertNotIn("requisites",d["letterAddressee"])
            self.assertNotIn("letterRequisiteProof",d)
            self.assert_slot(c,p,d,"Адресат","[НЕ ПРОВЕРЕНО] ООО «Северный Мост» (Подрядчик по договору)")


    def test_confirmed_native_role_requisites_do_not_copy_bank_account(self):
        from test_shared_library import project,upload
        from test_letter_sample import letter
        c=session();p=project(c,"Стенд банковского исключения")
        self.put_root(c,p,"Старое письмо.docx",letter("СТАРЫЙ АДРЕСАТ","СТАРЫЕ ДАННЫЕ"),"organization")
        upload(c,p,"Договор.txt",(
            "Договор: Б-8\nОбъект: Стенд банковского исключения\nГенподрядчик: ООО «Фиктивный Маяк»\n"
            "Заказчик: ООО «Учебный Контур»\nРеквизиты заказчика: р/с 00000000000000000001"
        ).encode(),"project","site","contract")
        d=self.ask(c,p,"Составь письмо заказчику о допуске")
        self.assertEqual(d["fields"]["Адресат"]["value"],"ООО «Учебный Контур»")
        self.assert_slot(c,p,d,"Адресат","ООО «Учебный Контур»")


    def test_third_entity_heading_before_requisites_rejects_both_or_one_ocr_pass(self):
        good=["ООО «Вектор»","ИНН "+RECIPIENT["ИНН"]+" / КПП "+RECIPIENT["КПП"]]
        other=["ООО «Тестовая Линия»","ИНН "+OWN["ИНН"]+" / КПП "+OWN["КПП"]]
        for text in ("ООО «Третья Сфера»","000 «Третья Сфера»","ООО Третья Сфера"):
            third=["ООО «Вектор»",text,"Почтовый адрес: 190010, г. Чужой, ул. Другая, д. 2",
                   "ИНН "+RECIPIENT["ИНН"]+" / КПП "+RECIPIENT["КПП"]]
            bad=rows(third)
            # The second pass can omit the third heading, while retaining
            # the same physical boxes for the later unrelated fields.
            for second in (bad,[bad[0],*bad[2:]]):
                with self.subTest(text=text,one_pass=second is not bad):
                    data={"policy":"separate-party-columns-v2","page":3,"pageSize":[1200,1800],"pageDigest":"digest",
                          "columns":{"left":{"region":[60,40,594,1206],"passes":{"6":bad,"4":second}},
                                     "right":{"region":[606,40,1140,1206],"passes":{"6":rows(other,700),"4":rows(other,700)}}}}
                    proof,reason=lr.prove_gate(data,party_data(),"Подрядчик")
                    self.assertIsNone(proof)
                    self.assertEqual(reason,"left-foreign-entity-before-boundary")
        # Repeated exact, explicitly declared full and short aliases are
        # this one entity, not a competing heading.
        own_aliases=[good[0],"Общество с ограниченной ответственностью «Проектная Компания Северный Вектор»",good[0],good[1]]
        a=rows(own_aliases)
        data={"policy":"separate-party-columns-v2","page":3,"pageSize":[1200,1800],"pageDigest":"digest",
              "columns":{"left":{"region":[60,40,594,1206],"passes":{"6":a,"4":a}},
                         "right":{"region":[606,40,1140,1206],"passes":{"6":rows(other,700),"4":rows(other,700)}}}}
        self.assertEqual(lr.prove(data,party_data(),"Подрядчик")["fields"]["ИНН"]["value"],RECIPIENT["ИНН"])

    def test_explicit_financial_or_representative_boundary_cuts_both_passes(self):
        own=["ООО «Вектор»","Место нахождения: 190000, г. Учебный, ул. Испытательная, д. 47",
             "ИНН "+RECIPIENT["ИНН"]+" / КПП "+RECIPIENT["КПП"],"ОГРН "+RECIPIENT["ОГРН"]]
        other=["ООО «Тестовая Линия»","ИНН "+OWN["ИНН"]]
        for boundary in ("Банковские реквизиты","Платежные реквизиты","Платёжные реквизиты организации","р/с 00000000000000000001","Банк: АО «Чужой банк»",
                         "В лице уполномоченного представителя","Подписант: учебное лицо"):
            a=rows([*own,boundary,"АО «Чужой банк»",
                    "Адрес: 190010, г. Чужой, ул. Банковская, д. 32","ИНН "+OWN["ИНН"],"КПП "+OWN["КПП"]])
            for b in (a,[*a[:len(own)],*a[len(own)+1:]]):
                with self.subTest(boundary=boundary,one_pass=b is not a):
                    data={"policy":"separate-party-columns-v2","page":3,"pageSize":[1200,1800],"pageDigest":"digest",
                          "columns":{"left":{"region":[60,40,594,1206],"passes":{"6":a,"4":b}},
                                     "right":{"region":[606,40,1140,1206],"passes":{"6":rows(other,700),"4":rows(other,700)}}}}
                    proof,reason=lr.prove_gate(data,party_data(),"Подрядчик")
                    self.assertEqual(reason,"ok")
                    fields=proof["fields"]
                    self.assertEqual(fields["ИНН"]["value"],RECIPIENT["ИНН"])
                    self.assertEqual(fields["ОГРН"]["value"],RECIPIENT["ОГРН"])
                    self.assertEqual(fields["КПП"]["value"],RECIPIENT["КПП"])
                    self.assertNotIn("Адрес из реквизитов договора",fields)
                    self.assertNotIn("Чужой банк",json.dumps(proof,ensure_ascii=False))
                    self.assertEqual(proof["headingProofs"]["Подрядчик"]["partyBlock"]["endY"],a[len(own)]["bbox"][1])

    def test_actual_foreign_company_scan_keeps_name_only_word_zip(self):
        if not helpers.extraction_ready():
            self.skipTest("Optional actual OCR resources unavailable")
        c=session();p=self.fresh_root(c)
        raw,_,_=raster_letter("Тестовая Линия")
        self.put_root(c,p,"Старое письмо.docx",raw,"organization")
        self.put_root(c,p,"Договор субподряда.pdf",scanned_contract(short=True,foreign=True,number="Т-89"),"project")
        d=self.ask(c,p,"Составь письмо заказчику о допуске")
        self.assertEqual(d["letterAddressee"]["provisional"]["value"],"ООО «Северный Мост»")
        self.assertNotIn("requisites",d["letterAddressee"])
        self.assert_slot(c,p,d,"Адресат","[НЕ ПРОВЕРЕНО] ООО «Северный Мост» (Подрядчик по договору)")
        with ZipFile(io.BytesIO(c.get(p+"/orders/"+d["id"]+"/package").raise_for_status().content)) as z:
            meta=json.loads(z.read("manifest.json"))
            self.assertNotIn("requisites",meta["letterAddressee"])

    def test_old_proof_policy_never_reuses_potentially_misbound_fields(self):
        candidate={"proofKind":"pdf-first-raster","doc":"source","revision":"r1","sourceDigest":"digest",
                   "formalRole":"Подрядчик","proof":{"parties":party_data()}}
        old_key=lr.digest({k:candidate[k] for k in ("doc","revision","sourceDigest","formalRole","proof")})
        self.assertNotEqual(old_key,lr.candidate_key(candidate))
        recipient={"provisional":dict(candidate)}
        lr.attach(recipient,{"letterRequisiteProof":{"key":old_key,"proof":{"fields":{"ИНН":{"value":"stale"}}}}},{})
        self.assertNotIn("requisites",recipient)
        self.assertNotIn("wordAddress",recipient["provisional"])
