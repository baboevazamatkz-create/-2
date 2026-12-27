#!/bin/sh
# Install into this isolated Linux checkout only; never start or migrate a database.
set -eu
umask 077
cd "$(dirname "$0")/.."
with_model=0
case "${1:-}" in
  "") ;;
  --with-model) with_model=1 ;;
  --help|-h)
    echo "sh scripts/setup_pilot.sh [--with-model]"
    echo "Устанавливает зависимости, E5, OCR, Vosk и собирает интерфейс."
    echo "--with-model скачивает дополнительно проверенную локальную Qwen 3-4B (около 2,5 ГБ)."
    exit 0 ;;
  *) echo "Неизвестный параметр. Используйте --help." >&2; exit 2 ;;
esac
if [ "$#" -gt 1 ]; then echo "Лишние параметры." >&2; exit 2; fi
if [ "$(uname -s)" != Linux ]; then echo "Нужен Linux с libseccomp2." >&2; exit 2; fi
if [ "$with_model" = 1 ] && [ "$(uname -m)" != x86_64 ]; then
  echo "Закреплённый раннер локальной Qwen предназначен для Linux x86_64." >&2
  exit 2
fi
for executable in uv node npm curl sha256sum tesseract; do
  command -v "$executable" >/dev/null || { echo "Не найдено: $executable" >&2; exit 2; }
done
node -e 'if (process.versions.node.split(".")[0] !== "24") { console.error("Для проверенного пилота нужен Node.js 24");process.exit(2) }'
if [ ! -x .venv/bin/python ]; then
  uv venv --python 3.12 .venv
fi
.venv/bin/python -c 'import ctypes,sys; assert sys.version_info[:2] == (3,12), "Нужен Python 3.12";ctypes.CDLL("libseccomp.so.2")'
export PATH="$PWD/.venv/bin:$PATH"
uv pip install --python .venv/bin/python -r requirements-acceptance.lock
npm ci --no-audit --no-fund
npm run build
sh scripts/semantic.sh
sh scripts/ocr.sh
sh scripts/voice.sh
if [ "$with_model" = 1 ]; then sh scripts/local_model.sh; fi
echo "Готово. Базы и аккаунты не создавались, сервер не запускался."
echo "Выполните: source .venv/bin/activate"
if [ "$with_model" = 1 ]; then
  echo "Для Qwen: export BIS_LOCAL_LLM_DIR=\"\$PWD/.data/local-intent\""
fi
echo "Первый вход: python scripts/pilot.py account create operator-test"
echo "Запуск: python scripts/pilot.py serve"
echo "Адрес: http://127.0.0.1:3115/"
