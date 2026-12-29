from copy import deepcopy
import unittest
from server import project_identity


class ProjectIdentity(unittest.TestCase):
    def example(self):
        return dict(blocks=[
            dict(id="root",type="project",name="Стенд",kind=""),
            dict(id="ours",type="organization",name='ООО "Северный мост"',kind="Генподрядчик"),
            dict(id="client",type="organization",name='АО "Меридиан"',kind="Заказчик"),
        ],docs=[dict(scope="organization",scopeExplicit=True,status="review",blocks=["root"],
                     lines=[dict(ref="Абзац 1",text='Общество с ограниченной ответственностью «Северный мост» ООО «Северный мост»')])])

    def test_unique_role_and_redundant_brand(self):
        self.assertEqual(project_identity.candidate(self.example(),"Генподрядчик"),"ours")

    def test_no_role_guess_and_no_body_or_foreign_scope(self):
        p=self.example()
        self.assertIsNone(project_identity.candidate(p,"Заказчик"))
        altered=deepcopy(p);altered["docs"][0]["lines"][0]["ref"]="Абзац 19"
        self.assertIsNone(project_identity.candidate(altered,"Генподрядчик"))
        altered=deepcopy(p);altered["docs"][0]["scope"]="project"
        self.assertIsNone(project_identity.candidate(altered,"Генподрядчик"))
        altered=deepcopy(p);altered["docs"][0]["blocks"]=["client"]
        self.assertIsNone(project_identity.candidate(altered,"Генподрядчик"))
        altered=deepcopy(p);altered["docs"][0]["demoSource"]=True
        self.assertIsNone(project_identity.candidate(altered,"Генподрядчик"))

    def test_conflicting_header_and_multiple_role_are_not_bound(self):
        p=self.example();p["docs"][0]["lines"].append(dict(ref="Абзац 2",text='Акционерное общество «Меридиан» АО «Меридиан»'))
        self.assertIsNone(project_identity.candidate(p,"Генподрядчик"))
        p=self.example();p["blocks"].append(dict(id="other",type="organization",name="ООО «Другой»",kind="Генподрядчик"))
        self.assertIsNone(project_identity.candidate(p,"Генподрядчик",explicit=True))

    def test_explicit_role_selection_without_form_is_a_user_decision(self):
        p=self.example();p["docs"]=[]
        self.assertEqual(project_identity.candidate(p,"Генподрядчик",explicit=True),"ours")
        self.assertIsNone(project_identity.candidate(p,"Генподрядчик"))
