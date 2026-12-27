#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p .data
archive=.data/vosk-model-small-ru-0.22.zip
check() { echo "961d5ff98a17f4aa6de69864d0aa71fa5bac682301d2b5d17a3f24c5c99a46d4  $1" | sha256sum -c -; }
if ! test -f "$archive" || ! check "$archive"; then
  curl -fsSL --retry 3 --retry-delay 2 --retry-max-time 360 --max-time 300 https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip -o "$archive.part"
  check "$archive.part"
  mv "$archive.part" "$archive"
fi
python -m zipfile -e "$archive" .data
