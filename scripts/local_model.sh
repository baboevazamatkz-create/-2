#!/bin/sh
# Optional Linux x86_64 CPU model, Apache 2.0 Qwen3-4B-GGUF and pinned llama.cpp.
# No credentials, no automatic model installation on startup.
set -eu
cd "$(dirname "$0")/.."
dir=.data/local-intent
mkdir -p "$dir"
cd "$dir"
bundle=llama-b13368-bin-ubuntu-x64.tar.gz
model=qwen3.gguf
bundle_sha=20bc773e5520fd593df1cd7f51d9845f4b7e565296fbda940db739727358ba83
model_sha=7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5
if ! test -f "$bundle" || ! echo "$bundle_sha  $bundle" | sha256sum -c -; then
  curl -fsSL --max-time 300 https://github.com/ggml-org/llama.cpp/releases/download/b13368/llama-b13368-bin-ubuntu-x64.tar.gz -o "$bundle.part"
  echo "$bundle_sha  $bundle.part" | sha256sum -c -
  mv "$bundle.part" "$bundle"
fi
# Never overlay arbitrary previous libraries. A new verified directory is installed
# once; the runtime checks all files against the bundle at every use.
if ! test -e llama-b13368; then
  work=$(mktemp -d .install-XXXXXX)
  tar -xzf "$bundle" -C "$work"
  mv "$work/llama-b13368" .
  rmdir "$work"
fi
if ! test -f "$model" || ! echo "$model_sha  $model" | sha256sum -c -; then
  curl -fsSL --retry 2 --max-time 900 https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf -o "$model.part"
  echo "$model_sha  $model.part" | sha256sum -c -
  mv "$model.part" "$model"
fi
echo "Модель установлена. Для локальной проверки задайте BIS_LOCAL_LLM_DIR=$PWD"
