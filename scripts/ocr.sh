#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
command -v tesseract >/dev/null
mkdir -p .data/tessdata
file=.data/tessdata/rus.traineddata
check() {
  echo "e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225  $file" | sha256sum -c -
}
if ! test -f "$file" || ! check; then
  curl -fsSL https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/87416418657359cb625c412a48b6e1d6d41c29bd/rus.traineddata -o "$file"
  check
fi
