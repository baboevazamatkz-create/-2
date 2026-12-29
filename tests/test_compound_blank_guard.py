"""Compact markers are not stale printed values; actual remnants stay blocked."""

import unittest

from fastapi import HTTPException
from test_pending_typed_blank import word

from server.draft_privacy import verify_direct_typed


class CompoundBlankGuard(unittest.TestCase):
    def test_compact_blank_primary_and_secondary_markers(self):
        verify_direct_typed(
            word(
                "Акт освидетельствования скрытых работ",
                "Материал: {{Материал}} · партия {{Партия}}",
                "Заказчик: {{Заказчик}}; Договор: {{Договор}}",
                "Работы: {{Работы}}; Объём: {{Объём}}",
                "Дата работ: {{Дата работ}}",
            )
        )

    def test_stale_printed_values_at_every_position(self):
        for line in (
            "Материал: Старый материал · партия {{Партия}}",
            "Материал: {{Материал}} · партия М-18",
            "Материал: {{Материал}} · старая партия {{Партия}}",
            "Материал: {{Материал}} · Объём: 12 м³ {{Партия}}",
            "Заказчик: {{Заказчик}}; Договор: {{Договор}} старый номер",
            "Заказчик: ООО Чужой; Договор: {{Договор}}",
            "Работы: {{Работы}}; Объём: 14 м³",
        ):
            with self.subTest(line=line), self.assertRaises(HTTPException):
                verify_direct_typed(word("Акт освидетельствования скрытых работ", line))


if __name__ == "__main__":
    unittest.main()
