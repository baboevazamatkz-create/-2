"""An optional broken E5 must never fail review or remove lexical search."""
import sys
from importlib.util import find_spec
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_shared_library import session, project, upload, snapshot
from server import knowledge


class InvalidModel(Exception):
    """Matches runtime-specific errors that are not RuntimeError subclasses."""


class E5Health(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        directory = Path(self.directory)
        (directory / "model_quantized.onnx").write_bytes(b"not an ONNX model")
        (directory / "tokenizer.json").write_text("{}", encoding="utf-8")
        self.enterContext(patch.object(knowledge, "MODEL", directory))
        self.enterContext(patch.object(knowledge, "_HEALTH", (None, False)))
        self.enterContext(patch.object(knowledge, "_FAILED", None))
        knowledge.model.cache_clear()
        self.addCleanup(knowledge.model.cache_clear)

    def review_and_search(self, marker):
        c = session()
        p = project(c, "Проверка локальной модели")
        d = upload(c,p,"Поставка.txt",f"Поставщик: {marker}", "project","site","record", confirm=False)
        response = c.post(p+"/docs/"+d["id"]+"/review",json={
            "status":"confirmed","kind":"record","scope":"project","version":d["revision"],
            "facts":[dict(key=f["key"],ref=f["ref"],value=f["value"],state="confirmed") for f in d["facts"]],
        })
        self.assertEqual(response.status_code,200,response.text[:300])
        self.assertEqual(c.get(p+"/docs/"+d["id"]).raise_for_status().json()["status"],"confirmed")
        hits=c.get(p+"/search",params={"q":marker}).raise_for_status().json()
        self.assertTrue(any(h["doc"]==d["id"] and marker in h["text"] for h in hits),hits)
        return c,p,d

    def test_missing_runtime_with_model_files_http_review_and_lexical(self):
        with patch.dict(sys.modules,{"onnxruntime":None}):
            c,p,d=self.review_and_search("ЛЕКСИЧЕСКИЙМАРКЕР")
            self.assertFalse(snapshot(c,p)["semantic"])
            self.assertFalse(knowledge.semantic_enabled())
            self.assertNotIn(d["id"],c.get(p+"/index").raise_for_status().json())

    def test_corrupt_weights_runtime_specific_exception_is_cached(self):
        failure=Mock(side_effect=InvalidModel("invalid protobuf"))
        runtime=SimpleNamespace(disable_telemetry_events=lambda:None,
                                SessionOptions=SimpleNamespace, InferenceSession=failure)
        tokenizer=SimpleNamespace(Tokenizer=Mock())
        with patch.dict(sys.modules,{"onnxruntime":runtime,"tokenizers":tokenizer}):
            c,p,d=self.review_and_search("МАРКЕРПОВРЕЖДЕНИЯ")
            self.assertFalse(snapshot(c,p)["semantic"])
            self.assertFalse(knowledge.semantic_enabled())
            self.assertNotIn(d["id"],c.get(p+"/index").raise_for_status().json())
            failure.assert_called_once() # no load attempt on every snapshot/search

    @unittest.skipUnless(find_spec("onnxruntime") and find_spec("tokenizers"), "Optional runtime not installed")
    def test_real_onnx_rejects_malformed_weights_without_http_failure(self):
        c,p,d=self.review_and_search("РЕАЛЬНЫЙСБОЙВЕСОВ")
        self.assertFalse(snapshot(c,p)["semantic"])
        self.assertNotIn(d["id"],c.get(p+"/index").raise_for_status().json())

    def test_indexing_failure_after_health_check_keeps_review(self):
        # The runtime can fail after a successful health probe. Isolate the
        # indexing boundary and confirm the document still remains searchable.
        with patch.object(knowledge,"semantic_enabled",return_value=True), \
                patch.object(knowledge,"encode",side_effect=knowledge.SemanticUnavailable("runtime lost")):
            c,p,d=self.review_and_search("МАРКЕРИНДЕКСАЦИИ")
            self.assertNotIn(d["id"],c.get(p+"/index").raise_for_status().json())

    def test_incomplete_files_do_not_claim_semantic(self):
        (Path(self.directory)/"tokenizer.json").unlink()
        with patch.object(knowledge,"encode") as encoder:
            self.assertFalse(knowledge.semantic_enabled())
            encoder.assert_not_called()


if __name__ == "__main__":
    unittest.main()
