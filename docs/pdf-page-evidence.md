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

## Повторно прочитать только пропущенные страницы

Кнопка «Перечитать документ» автоматически выбирает сокращённый путь, если
известная версия PDF-читалки посетила все страницы оригинала, сохранила
точный список неполностью распознанных физических страниц, а сохранённые
строки, поля, ссылки, предупреждения и контрольная сумма совместимы с её
структурой. Обновлять или разделять файл вручную не требуется. Повторяются
не более шести пропущенных страниц в пределах 90 секунд, каждая в новом
ограниченном процессе. При явном повторном чтении проверяются также страницы,
не распознанные до установки русского OCR. В интерфейсе учитываются только
страницы, запланированные/обработанные в текущем повторе, а не весь PDF.

Ранее полностью прочитанные страницы не перечитываются и их исходные
строки, позиции, поля и ссылки на неопределённость остаются на своих местах.
По-прежнему требуется полное распознавание целевой страницы без потери
какого-либо ранее извлечённого свидетельства. При улучшении создаётся новая
редакция со всеми исходными распознанными полями в состоянии «на проверке».
Ручные правки/подтверждения прежней редакции сохраняются в её архиве, но не
переносятся в новое чтение как сведения из PDF. Старые индексы и выдачи
оснований отзываются обычным атомарным порядком. Если ни одна страница не
улучшилась, прежняя редакция, её подтверждения и выдачи остаются неизменными,
а операция честно сообщает об этом. Следующая попытка той же редакции начинает
с последующих непрочитанных страниц, если ранее достигнут предел повторов.
Если часть оригинала ещё не посещена,
нет точного списка пропусков, версия неизвестна или структура несовместима,
выполняется обычное чтение всего оригинала. Отмена и конфликт изменений
не публикуют частичный результат. Итоговый оригинал побайтово неизменен.

Приёмка: `python -m unittest discover -v -s tests -p test_pdf_reread.py`
проверяет 85-страничную модель с тремя пропусками, сохранность остальных
страниц, архива и отзыв старого индекса, неизвестную структуру, отсутствие
улучшения, отмену, конфликт и настоящий шестистраничный русский скан.
Браузерный сценарий `tests/e2e/reread.spec.ts` проверяет отображение числа
страниц без ложного успеха на PDF с пустой страницей.

### Уточнение автоматического назначения

При успешном повторном чтении ранее не проверенного проектного PDF, который
старый распознаватель автоматически отнёс к договору или субподряду, явный
заголовок «Рабочая документация» / «Проектная документация» на полностью
обработанной физической странице 1 исправляет назначение на проектное.
Упоминание документации в договорном тексте, заголовки других страниц и
неполное чтение страницы 1 не дают такого основания. Выбранные пользователем
типы, область, привязки, оригинал и история сохраняются; если уже были ручная
проверка, исправления или прежнее повторное чтение, тип не меняется автоматически.
Старая ошибочная редакция остаётся в архиве чтения; новая всё равно требует
проверки извлечённых сведений.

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
8 independent isolated number rereads (different scale), 34 seconds worker
work deadline including geometry and 40 seconds isolated-process timeout per requested page. Limits and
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

### Irregular and connected engineering-table regions

Closed-cell geometry alone misses real CAD exports where the grid is connected to
sheet borders, columns/rows are merged, or several specifications share one
sheet. The reader now independently clusters repeated horizontal/vertical line
extents with continuously crossing visible dividers. It can expand a fragment
only when repeated wider strokes and both visible outer dividers support the
larger region. Gaps in the dividers separate stacked tables; a single surrounding
frame cannot merge them. Vector edge coordinates are optional fallback, and must
be corroborated by nearly continuous visible raster ink. Strong independently
supported raster candidates skip the expensive vector parse. A geometry-only
local diagnostic (`detect_page_regions(data, physical_page)`) returns candidate
boxes and counts, not document content or confirmed structure.

An irregular region is **not** a closed-cell grid. Its OCR crop includes a bounded
heading margin, clipped so it cannot include a neighboring selected table; long
grid strokes are suppressed on an OCR copy only. The original zoomed crop stays
available for comparison. Tesseract PSM 6 provides raw OCR lines with every word's
physical rectangle. An independent PSM 11 repeat at a tighter physical crop and changed rendering
scale is attempted after first-pass regions, within remaining time. Incidental
closed grids may be skipped to reserve pixel budget for these region retries.
Both segmentations are retained separately; an
OCR line is not an engineering row/column correspondence. Do not use these rows
as material quantities or AOSR data. Header/title cues identify possible tables;
regions with text-and-number rows but no recognized heading remain unclassified,
and drawing-only grids without these cues are not returned as specifications.

Limits remain one requested physical page, four candidate crops, 120 closed-grid
cells, and 12M total high-resolution pixels (up to 3M per irregular crop). Each
irregular OCR pass returns at most 60 lines/200 words. The work deadline including
geometry is 34 seconds and the isolated-process wall timeout remains 40 seconds.
An expired budget or ambiguous grid can still leave a source unread. No automatic
mark-to-physical-page selection, semantic material/quantity association or verified
volume calculation is implemented by this reader.

### Automatic page-targeted visual search in chat

For a technical question explicitly naming a structural mark (distinct exact
letter/digit spellings; no fuzzy Cyrillic/Latin glyph substitution), BIS can
select a **candidate** physical PDF page within the current authorized project
and source type. Exact mark plus specification/statement title in the same
extracted line has priority over general mark mentions. Only one eligible
source/page may be read automatically. Multiple matching title pages or marks,
missing exact spelling, ambiguous object or source, or a scan budget limit must
produce clarification rather than a guessed page. A user-supplied physical
page can narrow the scope; printed drawing-sheet numbers are not physical pages.

The read-only search uses only current native project design/estimate sources
(or journal/scheme/protocol for an explicitly actual-work question); a pending
native file can yield provisional OCR but never a confirmed fact. Confirmed
structured quantity answers and conflicts retain priority over this fallback,
unless the question explicitly requests visual table inspection. A request to
create an AOSR, estimate or other draft is not silently converted to a search.

The bounded one-page worker runs without holding a database writer transaction.
Before results are returned, the project version, selected source and its
placement/revision/digest, authorization and exact original bytes are checked
again. A changed source blocks the result. Chat shows distinct provisional
regions and raw first/alternate OCR lines. Nearby alternate readings can be
surfaced by visible vertical-band overlap but are **not** joined to a material,
unit, table or actual quantity. A mark on the selected page is not proof that a
neighboring table belongs to that mark. The result never confirms fields,
updates indexing, fills a draft or becomes an approved contextual source.
A confirmed source does not make its fresh visual OCR confirmed data.

### Targeted numeric OCR reread without correction by inference

A word may lose a decimal comma in both region OCR segmentations. An independent
small crop of the **original** physical word box at different high-DPI render
scales/margins and PSM 7/8/13 can expose another literal reading. The word handle
must already exist in the exact source-digest-bound visual inspection; arbitrary
coordinates, forged/stale handles and out-of-page boxes are rejected. The source
word text and box remain unchanged. Raw readings and their crop rectangles,
render scales and OCR confidence numbers are returned individually. A decimal
comma/dot is folded only for comparing spelling variants, not for deriving a
corrected number. `245` and `24,5` remain distinct candidates; no amount is chosen.

The visual page action attempts rereads for suspicious (low confidence or
conflicting) word boxes. A targeted technical question can also select numeric
word candidates in a matching raw visual band, not infer a quantity column.
Nearby OCR variants of the same physical word are deduplicated for the rerender,
not merged into a fact. At most four words, three independent crop OCR calls each,
1.2M total crop pixels, 16-second work deadline and 22-second isolated-process
wall timeout; unattempted/failed readings remain unverified and the first region
OCR is kept. No document data, approved facts, specification quantities, AOSR
fields, indexes or contextual fact receipts are modified. This is a spelling
check of visible candidates, not an automatic engineering-volume calculation.

### Drawing-note OCR separate from specification tables

Questions about drilling, depths, levels, slopes, drawing annotations or
explicit dimensions can target a **note** on an already-selected physical PDF
page. A specific material/count or explicit table question continues to use
visual table OCR instead. The note worker renders one bounded coarse page,
uses sparse PSM11 word boxes, splits text lines across large physical gaps,
excludes obvious independently detected grid regions, and locates up to two
local lines matching the requested lexical subject. A similar-looking mark or
another physical page is never included as proof. An OCR anchor on the page is
not proof of a relationship between the note and the requested construction.

Each candidate line is independently rendered again from the original PDF
pixels at two different higher scales, with a limited surrounding margin, and
read in PSM7. The original coarse OCR and both high-resolution readings,
physical rectangles, source digest and page reference are retained literally;
unit glyphs, commas and signs are not corrected by inference. If no matching
note is found, the assistant does not silently supply unrelated specification
amounts. Multiple local matches stay separate. Limit: two note candidates,
4M total crop pixels, 16-second work deadline and 22-second isolated-process
wall timeout; no page-wide high-resolution raster or OCR of other pages.
A note may still be missed because of ambiguous geometry, OCR spelling, or
limits. No computed volume, verified quantity, actual work record, draft field,
index entry or approved contextual fact is generated from these excerpts.
