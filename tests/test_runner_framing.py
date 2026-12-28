"""Exact pinned CLI output framing is already accepted; never broaden validators."""
import json
import unittest

from server import letter_drafting,local_intent,form_field_suggestion


class PinnedCLIFraming(unittest.TestCase):
    def test_exact_runner_trailer_drafting_and_strict_rejection(self):
        query=("Подготовь письмо заказчику с просьбой выделить помещение для хранения оборудования "
               "и согласовать режим доступа")
        requests=[{"anchor":"выделить помещение для хранения оборудования",
                   "sentence":"Просим выделить помещение для хранения оборудования."},
                  {"anchor":"согласовать режим доступа",
                   "sentence":"Просим согласовать режим доступа."}]
        raw=json.dumps({"requests":requests,"statements":[],"evidence":[]},ensure_ascii=False)
        trailer=" [end of text]\n\n\n"
        plain=letter_drafting.validate(query,[],raw)
        self.assertEqual(plain["requests"],[r["sentence"] for r in requests])
        self.assertEqual(letter_drafting.validate(query,[],raw+trailer),plain)
        empty='{"requests": [], "statements": [], "evidence": []}'
        for bad in (empty+trailer,raw+trailer+"[end of text]",raw+trailer+"extra",
                    "\x1b[0m"+raw+trailer,raw+trailer+"\x1b[0m",raw+" [other trailer]"):
            with self.subTest(raw=bad):
                self.assertIsNone(letter_drafting.validate(query,[],bad))

    def test_exact_runner_trailer_does_not_relax_field_selection(self):
        query="Кто обеспечивал поставку для сборки узла?"
        raw=json.dumps({"mentions":[{"key":"Поставщик","phrase":"Кто обеспечивал поставку"}]},ensure_ascii=False)
        plain=local_intent.validate(query,raw)
        self.assertEqual([k for k,_,_ in plain],["Поставщик"])
        self.assertEqual(local_intent.validate(query,raw+" [end of text]\n\n"),plain)
        self.assertFalse(local_intent.validate(query,raw+" [end of text] [end of text]"))
        hint={"choices":[{"id":"A"},{"id":"B"}]}
        self.assertEqual(form_field_suggestion.validate(hint,'{"choice":"B"} [end of text]\n\n'),{"id":"B"})
        self.assertIsNone(form_field_suggestion.validate(hint,'{"choice":"Z"} [end of text]\n\n'))
        self.assertIsNone(form_field_suggestion.validate(hint,'{"choice":"B"} [end of text] [end of text]'))


if __name__=="__main__":
    unittest.main()
