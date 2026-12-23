# Идеи после проверки веб-прототипа

Эти возможности отложены. В первую демонстрацию они не входят.

| Официальное описание | Что есть в продукте | Возможное применение |
| --- | --- | --- |
| [PlanRadar — документы](https://www.planradar.com/product/construction-document-management/) | Сравнение редакций, согласование в несколько шагов с отметками времени | Показать, кто проверил договор и какие поля черновика требуют повторной проверки при его замене |
| [Autodesk Forma Data Management](https://www.autodesk.com/products/forma-data-management/overview) | Отслеживание версий и восстановление прежних файлов | Восстановить прежнюю форму акта и установить, какая редакция использована для конкретного документа |
| [PlanRadar — отчёты](https://www.planradar.com/gb/lp/construction-reporting-software/) | Настраиваемые шаблоны отчётов | После испытания готовых бланков решить, нужен ли собственный редактор форм |

Для первых тестов достаточно загрузить готовые файлы. Не включать в прототип конструктор маршрутов согласования, редактор шаблонов, автоматическую отправку писем и постоянную синхронизацию локальных папок.

## Открытые проекты, изученные для реализации

| Решение | Как применено или почему отложено |
| --- | --- |
| [xyflow / React Flow](https://github.com/xyflow/xyflow) | Основа холста. Используются собственные карточки, ручные связи, масштаб и сохранение координат. |
| [Tesseract](https://github.com/tesseract-ocr/tesseract) и [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast) | Локальное распознавание русских сканов с оценкой уверенности по словам. |
| [python-docx](https://github.com/python-openxml/python-docx) | Чтение абзацев и таблиц, создание черновиков Word. |
| [Multilingual E5](https://huggingface.co/intfloat/multilingual-e5-small) и [версия ONNX](https://huggingface.co/Xenova/multilingual-e5-small) | Локальный поиск сходных фрагментов с префиксами запроса и документа и усреднением токенов. |
| [QTO Cloud](https://github.com/Ziyaddesigns/qto-cloud) и [IfcOpenShell](https://github.com/IfcOpenShell/IfcOpenShell) | Изучены подходы к подсчёту объёмов и работе с IFC. Для проверки прототипа выбрано сведение явных количеств из таблиц. Геометрия требует калибровки, единиц и независимой сверки. |
| [Docling](https://github.com/docling-project/docling) и [Camelot](https://github.com/camelot-dev/camelot) | Варианты для испытаний на сложных таблицах и многоуровневых заголовках. Перед подключением требуется сравнение с текущим чтением PDF на контрольном наборе. |
