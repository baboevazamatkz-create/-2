"""Exercise real ingestion and verify reuse of E5 in a fresh interpreter."""

import json
import os
import subprocess
import sys
import tempfile
from hashlib import sha256
from html import escape
from pathlib import Path
from shutil import copyfile
from time import perf_counter
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
OUT = ROOT / "dist/inspection/rag"


def ingest(tmp):
    from rag_examples import load_files, write

    from server.main import app

    with TestClient(app, client=("127.0.0.1", 50000)) as c:
        auth = "Bearer " + c.post("/api/session").json()["token"]
        c.headers["Authorization"] = auth
        url = (
            "/api/p/"
            + c.post("/api/projects", json={"project": {"name": "Терминал"}}).json()[
                "project"
            ]["id"]
        )
        folder = tmp / "inputs"
        write(folder)
        files = load_files(c, url, folder)
        counts = c.get(url + "/index").json()
        assert len(counts) == 9 and all(counts.values()), counts
        with ZipFile(OUT / "terminal.zip", "w") as z:
            for file, (scope, _) in files.items():
                label = {
                    "knowledge": "База знаний",
                    "organization": "База организации",
                    "project": "База проекта",
                }[scope]
                z.write(folder / file, label + "/" + file)
        return [auth, url, counts]


def restart():
    from server import knowledge
    from server.main import app

    auth, url, counts = json.load(sys.stdin)
    orig = knowledge.encode

    def encode(texts):
        assert all(t.startswith("query: ") for t in texts)
        return orig(texts)

    def offline(*a, **k):
        raise RuntimeError("Во время локального ответа обнаружен сетевой запрос")

    with (
        TestClient(app, client=("127.0.0.1", 50000)) as c,
        patch.object(knowledge, "encode", side_effect=encode) as enc,
        patch("socket.socket.connect", offline),
    ):
        c.headers["Authorization"] = auth
        assert c.post(url + "/index").json() == counts
        assert not enc.called

        def command(q):
            return (
                c.post(url + "/command", json={"query": q, "automatic": True})
                .raise_for_status()
                .json()
            )

        sections = []
        for q, expected in [
            (
                "Какая сумма отведена на разработку котлована под фундамент Ф-2?",
                ["1 850 000 тг", "120 м³", "совпадает"],
            ),
            (
                "Стоимость котлована под фундамент Ф-20",
                ["5 300 000 тг", "517", "504", "расходятся"],
            ),
            ("Стоимость котлована под фундамент Ф-99", ["не найдено"]),
            ("Какая сумма договора?", ["90 000 000"]),
            ("Когда проводят осмотр скрытых работ?", ["48 часов"]),
            ("Какие реквизиты заказчика?", ["000000000007"]),
        ]:
            start = perf_counter()
            ans = command(q)["result"]
            ms = round((perf_counter() - start) * 1000)
            print(q, ans["answer"], ms, flush=True)
            assert all(v in ans["answer"] for v in expected), ans
            refs = dict.fromkeys(
                escape(f["name"] + " · " + f["ref"]) for f in ans["sources"]
            )
            sections.append(
                f"<article><b>{q}</b><p>{escape(ans['answer'])}</p><small>{ms} мс · {'<br>'.join(refs) or 'Нет подтверждённой позиции'}</small></article>"
            )
        assert enc.call_count >= 6
        for name, q, values in [
            (
                "kp",
                "Подготовь коммерческое предложение на устройство временной дороги",
                ["Учебный порт", "000000000007", "временной дороги", "⟦Сумма⟧"],
            ),
            (
                "aosr",
                "Подготовь АОСР на устройство фундамента Ф-2",
                ["КЖ-22", "БетонПример", "11.03.2025", "Бетон B25"],
            ),
        ]:
            draft = command(q)["project"]["drafts"][0]
            assert draft["activeTemplate"] != "builtin"
            data = (
                c.get(url + "/orders/" + draft["id"] + "/word")
                .raise_for_status()
                .content
            )
            assert sha256(data).hexdigest() == draft["artifact"]["sha256"]
            file = OUT / (name + ".docx")
            file.write_bytes(data)
            text = subprocess.check_output(
                ["pandoc", str(file), "-t", "plain", "--wrap=none"], text=True
            )
            assert all(v in text for v in values) and "90 000 000" not in text, text
            sections.append(
                f'<article><b>{q}</b><pre>{escape(text.strip())}</pre><a download href="{file.name}">Скачать черновик Word</a></article>'
            )
    copyfile(ROOT / "docs/evaluation/voice-terminal.png", OUT / "voice.png")
    (OUT / "index.html").write_text(
        """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Три базы · СтройСвод</title><style>
body{max-width:760px;margin:auto;padding:30px 16px 60px;color:#142a43;background:#f2f6fc;font:17px/1.55 system-ui}article{background:white;border:1px solid #dbe6f5;padding:20px;border-radius:16px;margin:14px 0}a{color:#1258be;font-weight:600}pre{white-space:pre-wrap;font:inherit;line-height:1.35}small{color:#506687}h1,h2{line-height:1.2}nav{display:flex;flex-wrap:wrap;gap:20px}</style>
<nav><a href="/">Открыть СтройСвод</a><a download href="terminal.zip">Девять учебных файлов ZIP</a></nav>
<h1>Три базы и локальный помощник</h1>
<p>Контрольный проект «Терминал» · 9 вымышленных документов · """
        + str(sum(counts.values()))
        + """ векторов E5. Файлы загружены через API. После перезапуска процесс прочитал сохранённый индекс и кодировал только вопросы. На время ответов и сборки Word исходящие сетевые соединения процесса заблокированы.</p>
<h2>Что изменилось</h2>
<p>На этих девяти файлах сборка 7fec37b дала 0 из 6 прямых ответов и 0 из 2 готовых файлов после одного поручения. Три вопроса открывали поиск, два вели к авансу, ещё один запускал акт. В текущей сборке проверены 6 из 6 ответов и 2 из 2 файлов на загруженных бланках. Это контрольный комплект. Точность на незнакомых архивах ещё предстоит измерить.</p>
<h2>Быстрая проверка</h2>
<p>Откройте «Три базы» → «Открыть учебный проект „Терминал“». У строки поручения появятся кнопки «Котлован Ф-2», «Сверить Ф-20», «Составить КП» и «АОСР на Ф-2». Приложение заново разбирает вымышленные документы. Ваши проекты останутся на месте.</p>
<h2>Как повторить загрузку вручную</h2><ol><li>Распакуйте ZIP. В приложении откройте «Три базы» → «Свой проект». Выберите роль генподрядчика.</li>
<li>Укажите ООО СтройПроверка, проект «Терминал», заказчика ООО Учебный порт и субподрядчика ООО БетонПример. Поле объекта оставьте пустым.</li>
<li>Через плюс у каждой базы добавьте файлы из одноимённой папки. Проверьте и подтвердите каждый документ. Дождитесь счётчика векторов.</li>
<li>Нажмите «К помощнику». Введите вопрос или нажмите микрофон, остановите запись и отправьте текст.</li></ol>
<h2>Результаты прогона</h2><p>Время относится к одному локальному запросу API. Первый запрос включает загрузку модели. Время передачи через интернет не учитывается.</p>"""
        + "".join(sections)
        + """
<h2>Диктовка</h2><p>В отдельном прогоне Chromium получил русскую фразу через виртуальный микрофон. Vosk распознал «номер два» и ошибся в окончании слова «выделена». Отправленный без правок вопрос дал верную сумму и две ссылки. Микрофон конкретного телефона не проверялся.</p><details><summary>Посмотреть экран с ответом</summary><img src="voice.png" width="390" style="max-width:100%" alt="СтройСвод показал сумму и строки двух таблиц после диктовки"></details>
<h2>Границы проверки</h2><p>Сумма на Ф-2 взята из сметы, объём проверен по рабочей документации. В договоре указана только общая цена. В КП стоимость допработы оставлена пустой. Дата в акте взята из журнала. Word проверен по контрольной сумме и повторно прочитан Pandoc.</p>
<p>Помощник извлекает цитаты, проверяет поля по правилам и собирает DOCX. Незнакомые обозначения и нестандартные бланки могут потребовать правки при проверке. Расчёт по геометрии чертежа не выполняется. Используйте обезличенные копии. Черновики требуют проверки перед подписанием.</p></html>""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["restart"]:
        restart()
    else:
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory() as tmp:
            os.environ.update(STROYSVOD_DB=str(Path(tmp) / "isolated.db"), BIS_LAB="0")
            state = ingest(Path(tmp))
            subprocess.run(
                [sys.executable, __file__, "restart"],
                input=json.dumps(state),
                text=True,
                check=True,
            )
