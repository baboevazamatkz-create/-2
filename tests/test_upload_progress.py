import unittest
from server import upload_progress
from test_shared_library import session, project
from test_structured_documents import native_pdf

class UploadProgress(unittest.TestCase):
    def test_page_progress_and_owner_isolation(self):
        client = session()
        p = project(client, "Проверка прогресса")
        key = "test-pages-1234567890"
        path = p + "/uploads/" + key + "/progress"
        self.assertEqual(client.get(path).raise_for_status().json(), {"processed":0,"total":None})
        response = client.post(p+"/upload?job="+key,files={"file":("Synthetic.pdf",native_pdf(11),"application/pdf")})
        response.raise_for_status()
        self.assertEqual(client.get(path).raise_for_status().json(), {"processed":11,"total":11})
        other=session()
        self.assertEqual(other.get(path).status_code,404)
        other_project=project(client,"Другой контекст")
        self.assertEqual(client.get(other_project+"/uploads/"+key+"/progress").raise_for_status().json(), {"processed":0,"total":None})
        self.assertFalse(upload_progress.valid("short"))
