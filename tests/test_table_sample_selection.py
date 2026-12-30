import unittest
from server.table_sample import _specific_work_sample


class NativeWorkSelection(unittest.TestCase):
    def test_unique_work_filename_only_after_derivation(self):
        a=({"name":"АОСР - Сборка металлических ферм.docx"},{"title":"Акт освидетельствования скрытых работ"})
        b=({"name":"АОСР - Устройство бетонной подушки.docx"},{"title":"Акт освидетельствования скрытых работ"})
        self.assertEqual(_specific_work_sample([a,b],"Подготовь АОСР на сборку металлических ферм К7"),a)
        self.assertIsNone(_specific_work_sample([a,b],"Подготовь АОСР"))
        self.assertIsNone(_specific_work_sample([a,b],"Подготовь АОСР на сборку"))
        self.assertIsNone(_specific_work_sample([a,a,b],"Подготовь АОСР на сборку металлических ферм"))
