"""Fresh documents useful before review, without promoting any facts."""
import unittest
from importlib.util import find_spec

from test_shared_library import project, session
from server import knowledge


class Provisional(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.org = self.c.post("/api/organizations", json={"name":"Фиктивная Станция"}).raise_for_status().json()["id"]
        self.path = project(self.c, "Синтетическая стройка", self.org)
        self.other = project(self.c, "Другой объект", self.org)

    def upload(self, path, name, text, block="site", scope="project"):
        r = self.c.post(path + "/upload", params={"block":block, "scope":scope},
                        files={"file":(name, text.encode())}).raise_for_status().json()
        return self.c.get(path + "/docs/" + r["uploaded"]).raise_for_status().json()

    def search(self, q, path=None):
        return self.c.get((path or self.path) + "/search", params={"q":q}).raise_for_status().json()

    def command(self, query):
        return self.c.post(self.path + "/command", json={"query":query,"automatic":True}).raise_for_status().json()["result"]

    def test_unreviewed_native_excerpts_and_lifecycle(self):
        native = self.upload(self.path, "пояснение.txt", "Узел КРИСТАЛЛБИРЮЗА обслуживается по средам.\nМатериал: керамика")
        self.upload(self.other, "соседний.txt", "КРИСТАЛЛБИРЮЗА СЕКРЕТСОСЕДА")
        self.upload(self.path, "Образец.txt", "КРИСТАЛЛБИРЮЗА НЕБРАТЬАРХИВ")
        self.assertEqual(native["status"],"review")
        result = self.command("Когда обслуживается узел КРИСТАЛЛБИРЮЗА?")
        self.assertEqual(result["kind"], "clarify", result)
        self.assertIn("не проверено", result["answer"])
        self.assertIn("Узел КРИСТАЛЛБИРЮЗА обслуживается по средам.", result["answer"])
        self.assertNotIn("СЕКРЕТСОСЕДА", str(result))
        self.assertNotIn("НЕБРАТЬАРХИВ",str(result))
        hits = self.search("КРИСТАЛЛБИРЮЗА")
        self.assertEqual({h["doc"] for h in hits},{native["id"]})
        self.assertTrue(all(h["provisional"] and h["revision"] == native["revision"] for h in hits))
        self.assertTrue(all(any(h["ref"] == l["ref"] and h["text"] in l["text"] for l in native["lines"]) for h in hits))
        # Upload to the same own organization in another project does not grant access.
        self.assertNotIn("по средам",str(self.search("КРИСТАЛЛБИРЮЗА", self.other)))
        unchanged = self.c.get(self.path + "/docs/" + native["id"]).json()
        self.assertEqual(unchanged["status"], "review")
        self.assertTrue(all(f["state"] == "pending" for f in unchanged["facts"]))
        self.c.post(self.path+"/docs/"+native["id"]+"/review", json={
            "status":"rejected", "version":native["revision"], "facts":[]
        }).raise_for_status()
        self.assertFalse(self.search("КРИСТАЛЛБИРЮЗА"))

    def test_three_bases_and_not_definitive(self):
        for scope, block in (("project","site"),("organization","company"),("knowledge","rules")):
            d=self.upload(self.path, f"{scope}.txt", f"Контрольный маркер ПЛОМБА{scope.upper()} в журнале", block, scope)
            hits=self.search(f"ПЛОМБА{scope.upper()}")
            self.assertTrue(any(h["doc"]==d["id"] and h["scope"]==scope and h["provisional"] for h in hits), hits)
        d = self.upload(self.path, "Договор учебный.txt", "Договор: Т-999\nАванс: 27 процентов")
        answer = self.command("Какой аванс?")
        self.assertEqual(answer["kind"],"clarify",answer)
        self.assertIn("не проверено",answer["answer"])
        self.assertTrue(any(h["doc"]==d["id"] and h["provisional"] for h in answer["sources"]))
        self.assertNotIn("Аванс по договору №",answer["answer"])

    @unittest.skipUnless(knowledge.semantic_enabled() and find_spec("onnxruntime") and find_spec("tokenizers"), "Optional E5 weights/runtime not installed")
    def test_real_e5_provisional(self):
        d=self.upload(self.path,"Записка.txt","Рабочих доставляют автобусом на строительную площадку каждый понедельник.")
        import hashlib
        cache_key = (self.path.rsplit("/",1)[-1], hashlib.sha256(knowledge.mask(d["lines"][0]["text"]).encode()).digest())
        self.assertIn(cache_key, knowledge.CACHE, "upload background should warm local RAM vector cache")
        hits=self.search("Транспорт сотрудников к месту работы")
        self.assertTrue(any(h["doc"]==d["id"] and h["ranking"]=="hybrid" and h["provisional"] for h in hits),hits)
        self.assertFalse(self.search("Транспорт сотрудников к месту работы",self.other))
