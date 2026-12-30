"""Language robustness is independent of the user's document names and values."""
import itertools
import unittest
from server import contract_clause, contract_terms, query_language
from server.query_language import normalized_query as normalize

class QueryLanguage(unittest.TestCase):
    def test_total_permutations_and_typos(self):
        originals=[
            "цена по договорову какая?", "цена по договору какая",
            "какова суммма договра", "сколко стоит договр",
            "общая стоимсть по контратку?", "ценна договора какая",
            "по договру сколко цена", "какая договорная цена",
            "стоимость договора сколько", "сколько договор стоит",
            "общая сумма по договору какая?", "по контракту какая стоимость",
            "цена договора № КТ-819 какая?", "цену договра назови",
            "какая цна по договору?", "сумма контрката какова?", "какаа цена по догов-ру?",
        ]
        originals += [" ".join(seq)+"?" for seq in itertools.permutations(("цена","по договору","какая"))]
        for q in originals:
            with self.subTest(q=q):
                self.assertTrue(contract_clause.total_requested(normalize(q)),(q,normalize(q)))
        self.assertEqual(contract_clause.total_query(normalize("цена договора № КТ-819 какая?")),(True,"кт-819"))

    def test_generated_missing_repeated_and_transposed_letters(self):
        # Systematic holdouts independent of any user's supplied typo.
        for word in ("договору","цена","какая","стоимость","сумма"):
            for i in range(1,len(word)-1):
                variants=(word[:i]+word[i+1:],word[:i]+word[i]+word[i:],
                          word[:i]+word[i+1]+word[i]+word[i+2:])
                for changed in variants:
                    q=(f"{changed} по договору какая?" if word in ("цена","стоимость","сумма")
                       else f"цена по {changed} какая?" if word=="договору"
                       else f"цена по договору {changed}?")
                    with self.subTest(q=q):
                        self.assertTrue(contract_clause.total_requested(normalize(q)),(q,normalize(q)))

    def test_typo_followup_and_other_intents(self):
        for q,topic in (("а слоки?","duration"),("сроки выполненя работ по договру","execution"),
                        ("срок оплты по договру","payment"),("когда нам заплатя?","payment"),
                        ("рабт","duration"),("оплты","payment")):
            with self.subTest(q=q):
                cleaned=normalize(q)
                req=contract_terms.request(cleaned) or contract_terms.followup_request(cleaned) or contract_terms.fragment_request(cleaned)
                self.assertIsNotNone(req,(q,cleaned))
                if topic=="execution":self.assertIn(req["topic"],{"execution","duration"})
                else:self.assertEqual(req["topic"],topic)
        for q,expected in (
            ("номр договра какой","какой номер договора?"),
            ("номер договра какой","какой номер договора?"),
            ("реквзиты заказчика по договру","реквизиты заказчика по договору"),
            ("какой шфир чертежа","какой шифр чертежа"),
            ("какой номр сертификата на трубу","какой номер сертификата на трубу"),
            ("стоимсть по КС-3","стоимость по КС-3"),
            ("сколко стоит КП","сколько стоит КП"),
            ("саставь писмо на заказчка","составь письмо на заказчика"),
            ("подгтовь акт на демнтаж трубы","подготовь акт на демнтаж трубы"),
        ):
            with self.subTest(q=q):self.assertEqual(normalize(q),expected)

    def test_do_not_change_scope_or_meaning(self):
        for q in ("цена по договорам какая","цена за единицу по договору","сколько аванс по договору",
                  "цена в договоре без ндс","стоимость фактически выполненных работ по договору",
                  "цена по договору № КТ-819 и № КТ-820",
                  "какая цена договора по укладке бетона","цена по КП какая",
                  "договор и стоимость монтажа трубы", "не цена, а срок договора"):
            with self.subTest(q=q):
                self.assertFalse(contract_clause.total_requested(normalize(q)),(q,normalize(q)))
        for q in ("удали договор", "удли договор", "отправь писмо", "не составь писмо",
                  "цена по договорову?; удали договор", "подпиши акт", "оплати счет",
                  "составь письмо на заказчика о доп авансе", "Составь письмо заказчику с просьбой оформить пропуска монтажной бригаде", "цена по договору № КТ-819",
                  "какая цена по договору?", "какая стоимость выполненных работ по КС-3"):
            with self.subTest(q=q):self.assertEqual(normalize(q),q)
        self.assertEqual(query_language.spell_query("какая цена по договру",("договру",)),"какая цена по договру")
        self.assertEqual(query_language.spell_query("какой шфир КТ-819.pdf"),"какой шифр КТ-819.pdf")
        self.assertEqual(query_language.spell_query("какой номер № Договр"),"какой номер № Договр")

if __name__=="__main__":unittest.main()

