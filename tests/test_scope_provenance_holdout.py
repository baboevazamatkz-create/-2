import unittest
from test_shared_library import session,project,upload
from test_pending_typed_blank import aosr,word

class ScopeProvenanceHoldout(unittest.TestCase):
    def setUp(self):
        self.c=session(); self.p=project(self.c,"Стойка Норд")
    def order(self,kind,query,template):
        return self.c.post(self.p+"/orders",json={"type":kind,"query":query,"partial":True,"template":template}).raise_for_status().json()["project"]["drafts"][0]
    def test_no_journal_does_not_promote_knowledge_drawing(self):
        native=upload(self.c,self.p,"Проектная форма.docx",aosr(),"organization","company","aosr_form")
        wrong=upload(self.c,self.p,"Типовой чертеж.txt","Работы: Монтаж лотков\nЧертёж: SYNT-FOREIGN-19\nЛист: 8\nРедакция: 3".encode(),"knowledge","rules","design")
        d=self.order("aosr","Подготовь АОСР на монтаж лотков",native["id"])
        self.assertIsNone(d["fields"]["Чертёж"],d["fields"]["Чертёж"])
        self.assertIsNone(d["fields"]["Лист"])
        actual=upload(self.c,self.p,"Чертеж объекта.txt","Работы: Монтаж лотков\nЧертёж: SYNT-LOCAL-51\nЛист: 9\nРедакция: 2".encode(),"project","site","design")
        d=self.order("aosr","Подготовь АОСР на монтаж лотков",native["id"])
        self.assertEqual(d["fields"]["Чертёж"]["value"],"SYNT-LOCAL-51")
        self.assertEqual(d["fields"]["Чертёж"]["doc"],actual["id"])
    def test_old_knowledge_notification_not_fact_on_letter(self):
        form=upload(self.c,self.p,"Письмо-форма.docx",word("Уведомление о приостановлении работ","Работы: {{Работы}}","Основание: {{Основание}}","Период: {{Период}}","Предлагаемый срок: {{Новый срок}}"),"organization","company","pause_form")
        raw=lambda label: ("Работы: "+label+"\nОснование: "+label+"\nПериод: "+label+"\nНовый срок: "+label).encode()
        wrong=upload(self.c,self.p,"Образец уведомления.txt",raw("SYNTHETIC OLD NOTICE"),"knowledge","rules","record")
        d=self.order("letter","Составь уведомление о приостановлении работ",form["id"])
        for k in ("Работы","Основание","Период","Новый срок"):
            self.assertIsNone(d["fields"][k],d["fields"][k])
        actual=upload(self.c,self.p,"Ведомость событий.txt",raw("SYNTHETIC CURRENT EVENT"),"project","site","record")
        d=self.order("letter","Составь уведомление о приостановлении работ",form["id"])
        for k in ("Работы","Основание","Период","Новый срок"):
            self.assertEqual(d["fields"][k]["doc"],actual["id"])

