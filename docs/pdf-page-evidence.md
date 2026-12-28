# Подтверждённые записи на физических страницах PDF

В регламентах и рабочей документации в обычном текстовом PDF поля `Работы`, `Требуется`, `Чертёж`, `Лист` и другие извлекаются с физическим указателем `Стр. N · строка`, но до этого исправления несколько страниц могли стать одной общей записью. При нескольких разных работах это приводило к отказу даже при подтверждённом основании на нужной странице.

Теперь при подтверждении регламента или рабочей документации PDF **без уже извлечённых структурированных групп таблиц/строк** сервер выводит группы `pdf-page:N` из исходного указателя физической страницы. Страница допускается как запись, только если на ней есть ровно одно исходное поле `Работы` и оно подтверждено без изменения значения. Два исходных поля работ на одной странице, отклонённое или изменённое поле работ и страница без собственного якоря не связываются с работой соседней страницы (`pdf-unbound:*`): их значения видны в документе, но не участвуют в типизированном связывании. Сроки действия/статус остаются общими и консервативными; истечение на первой странице не снимается на второй. Количества, чертёж, лист и требования не наследуются с соседней страницы. Договоры, журналы, сметы и существующие структурированные таблицы не меняют группировку в этом ограниченном исправлении.

Для ранее подтверждённого PDF откройте его и подтвердите поля заново — сервер создаст новую редакцию и рассчитает группы. Повторная загрузка побайтово одинакового оригинала сама по себе не обновляет редакцию; ранее опубликованную редакцию общей библиотеки потребуется опубликовать/подключить заново по обычным правилам после отзыва старой. Старые подтверждения не изменяются задним числом. PDF с рисунками, сканами, сложными продолжениями между страницами или смешанной табличной структурой требует отдельной проверки; это не обещание полного автоматического проектного разбора.

`python -m unittest discover -v -s tests -p test_mixed_formats.py` создаёт реальные двухстраничные PDF с кириллицей через LibreOffice, DOCX паспорта и формы, XLSX журнал; проверяет страницу/ряд источника, соседние работы, редактируемый DOCX, оригиналы и хеши пакета, переподтверждение старой редакции, срок действия и неоднозначный лист чертежа. Без LibreOffice тест честно пропускается.


При пакетном чтении сканов после основного прохода автоматически повторно
проверяются не более шести уже посещённых неполностью распознанных страниц,
каждая в отдельном новом OCR-процессе. Дополнительная проверка ограничена 90
секундами (и общим прежним пределом чтения 1200 секунд); новый процесс
запускается только если остаётся полное 45-секундное окно. При отсутствии
русских данных OCR повтор не запускается. Страница заменяется только при полном
ответе по тому же физическому номеру, дополнительном тексте, точном сохранении
ранее извлечённых строк, полей, позиций и указателей неопределённости, а также
соблюдении общих лимитов. Если повторное OCR перестроило нумерацию строк или
дало противоречивые результаты, сохраняется первоначальная неполная
страница. Не меняются оригинал, состояние проверки фактов и предупреждения
о других страницах. Индикатор обработанных страниц не увеличивается при
повторе; отмена чтения по-прежнему проверяется на каждой части.

Приёмка: `python -m unittest discover -v -s tests -p test_pdf_retry.py`
проверяет только пропущенные страницы, конец документа, порядок физических
указателей, пределы времени и объёма, сохранность первоначальных строк и
предупреждений, отмену и настоящий синтетический скан при установленном OCR.

## Targeted visual PDF table inspection (provisional)

A separate read-only action in a native PDF document's details reads an explicit
**physical** page (not a guessed drawing-sheet number). It detects closed grid
components on a bounded page raster, then renders each independent table region
at higher resolution. Grid strokes are excluded from OCR by using cell interiors.
Tesseract word boxes must fit wholly inside one cell; ambiguous crossing words
are not assigned. The original region preview and page-relative cell rectangles
(top-left rendered coordinates in PDF canvas units), physical row/cell references,
source digest and revision accompany the OCR candidates. Native CAD glyph encodings
and invisible native text are not used by this reader.

The reader is independent of material names and expected decimal values. Adjacent
tables stay separate, including identical material names. Horizontally merged
cells retain their spans. Broken grids, vertically merged or overlapping regions,
connected stray drawing lines, noisy/too-small regions, and unruled specifications
may not be recognized. Limit: 4 regions, 120 cells, 12M high-resolution pixels,
8 independent isolated number rereads (different scale), 28 seconds worker OCR
budget and 40 seconds isolated-process timeout per requested page. Limits and
unread cells remain visible. Independent rereads can disagree even at high OCR
confidence, so both raw readings are shown rather than selecting a quantity.
Matching readings still do not establish accuracy.

All results are `unverified` and read-only; the endpoint does not change revision,
confirmation, facts, items, indexing or draft data. Project and actual work are
never inferred from a grid heading. It cannot yet generate a verified material
volume or AOSR from image-only tables. This is a page-selective engine that future
orchestration can call after resolving the requested source and physical page;
no automatic sheet selection is claimed. A source may require a separate visual
inspection even when its ordinary page traversal reported all pages visited.
