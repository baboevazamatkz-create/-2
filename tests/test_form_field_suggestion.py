"""Validated local hints cannot fill facts, approve layouts or expose old cells."""
import json
import unittest
from unittest.mock import patch

from server import form_field_suggestion
from test_form_fields import caption_form
from test_shared_library import project, session, upload, snapshot


class FormFieldSuggestion(unittest.TestCase):
    def setUp(self):
        self.c=session()
        self.p=project(self.c,"Синтетические подсказки")
        self.src=upload(self.c,self.p,"Форма-17.docx",caption_form(),"knowledge","rules","other",confirm=False)
        result=self.c.post(self.p+"/command",json={"query":"Создай протокол измерений","automatic":True}).raise_for_status().json()
        self.d=result["project"]["drafts"][0]
        self.h=next(h for h in self.d["formFieldMap"] if len(h["choices"])>1)
        self.available=self.enterContext(patch("server.local_intent.available",return_value=True))
        self.verified=self.enterContext(patch("server.local_intent.verify_installation",return_value=True))
        settings=self.c.post(self.p+"/local-planner",json={"enabled":True,"version":result["project"]["version"]}).raise_for_status().json()
        self.version=settings["project"]["version"]
        self.url=self.p+"/orders/"+self.d["id"]+"/form-field-suggestion"

    def test_valid_choice_is_hint_only_no_old_data(self):
        chosen=self.h["choices"][0]
        def reply(prompt,schema,mode):
            self.assertEqual(mode,"field_hints")
            self.assertNotIn("ПРЕЖНИЙ",prompt)
            self.assertNotIn("СТАРОЕ ИМЯ",prompt)
            self.assertEqual(json.loads(prompt)["choices"],self.h["choices"])
            self.assertIn(chosen["id"],schema["properties"]["choice"]["enum"])
            return json.dumps({"choice":chosen["id"]})
        with patch("server.local_intent.complete",side_effect=reply):
            r=self.c.post(self.url,json={"version":self.version,"field":self.h["field"]}).raise_for_status().json()
        self.assertEqual(r["suggestion"],chosen)
        self.assertFalse(r["applied"])
        self.assertEqual(snapshot(self.c,self.p)["project"]["version"],self.version)
        unchanged=snapshot(self.c,self.p)["project"]["drafts"][0]
        self.assertEqual(unchanged["formFieldMap"],self.d["formFieldMap"])
        self.assertTrue(all(v is None for v in unchanged["fields"].values()))

    def test_unknown_or_extra_model_output_rejected(self):
        for raw in ('{"choice":"fabricated"}','{"choice":"'+self.h["choices"][0]["id"]+'","value":"invented"}',
                    '{"choice":"x","choice":"'+self.h["choices"][0]["id"]+'"}'):
            with patch("server.local_intent.complete",return_value=raw):
                r=self.c.post(self.url,json={"version":self.version,"field":self.h["field"]}).raise_for_status().json()
            self.assertIsNone(r["suggestion"])
            self.assertFalse(r["applied"])
        self.assertIsNone(form_field_suggestion.validate(self.h,'{"choice":""}'))

    def test_stale_version_or_other_owner_blocked(self):
        with patch("server.local_intent.complete",side_effect=AssertionError("model must not run")):
            self.assertEqual(self.c.post(self.url,json={"version":self.version-1,"field":self.h["field"]}).status_code,409)
            other=session()
            self.assertEqual(other.post(self.url,json={"version":self.version,"field":self.h["field"]}).status_code,404)
