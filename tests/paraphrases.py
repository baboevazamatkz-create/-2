"""Russian intent calibration cases and a separate blind run. No model API calls."""

import json
import sys

from server.workflow import interpret

CALIBRATION = (
    ("advance", "Сколько нам должны перечислить до начала работ?"),
    ("aosr", "Нужен документ на то, что потом закроем бетоном"),
    ("delay", "Руководство заказчика нужно уведомить, что объект будет сдан позже"),
    ("checklist", "Готовы ли бумаги к сдаче?"),
    ("signers", "Чью подпись вправе ставить на акте?"),
    ("aosr", "Ведём монолит, вязка арматуры фундамента закончена"),
    ("delay", "Попроси согласовать новый день окончания работ"),
    ("search", "Сколько метров кабеля осталось закупить?"),
    ("signers", "От лица кого допускается визировать акт?"),
    ("advance", "На какую часть цены можем рассчитывать до выхода на площадку?"),
    ("spec", "Сведи объёмы материалов по позициям"),
    ("search", "Где наш акт?"),
)

CHECK = (
    ("delay", "Согласуй с заказчиком более позднюю дату ввода объекта"),
    ("checklist", "Можно нести комплект в технадзор или нужно ещё что-то приложить?"),
    ("aosr", "Фундамент связали, надо освидетельствовать перед заливкой"),
    ("advance", "Определите долю оплаты до мобилизации на объект"),
    ("signers", "Чья виза требуется на исполнительном акте?"),
    ("search", "В каком файле лежит последний акт на бетон?"),
    ("search", "Как попасть к месту погрузки?"),
    ("search", "В какой папке храним сканы?"),
    ("spec", "Объедини две ведомости в общий перечень материалов"),
    ("letter", "Давай известим клиента, что работы временно встали"),
    ("advance", "Какой процент цены договора платится вперёд?"),
    ("checklist", "Проведи ревизию состава исполнительного пакета"),
)

if __name__ == "__main__":
    assert "server.storage" not in sys.modules, "Проверка фраз не должна открывать БД"
    data = {}
    for group, questions in (("calibration", CALIBRATION), ("check", CHECK)):
        results = []
        for expected, q in questions:
            intent, method = interpret(q)
            results.append(
                dict(
                    query=q,
                    expected=expected,
                    route=intent,
                    method=method,
                    matched=intent.removeprefix("suggest_") == expected,
                )
            )
        data[group] = results
    print(json.dumps(data, ensure_ascii=False, indent=2))
