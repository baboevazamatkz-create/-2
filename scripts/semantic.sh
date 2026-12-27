#!/bin/sh
# Optional local Russian + multilingual semantic retrieval. Hashes from model LFS metadata.
set -eu
cd "$(dirname "$0")/.."
model="https://huggingface.co/Xenova/multilingual-e5-small/resolve/761b726dd34fb83930e26aab4e9ac3899aa1fa78"
mkdir -p .data/e5
install_file() {
  path=".data/e5/${1##*/}"
  if [ -f "$path" ] && echo "$2  $path" | sha256sum -c - ; then
    return
  fi
  curl -fsSL --retry 3 --retry-delay 2 --retry-max-time 240 --max-time 180 "$model/$1" -o "$path.part"
  echo "$2  $path.part" | sha256sum -c -
  mv "$path.part" "$path"
}
install_file tokenizer.json 0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39
install_file onnx/model_quantized.onnx f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193
