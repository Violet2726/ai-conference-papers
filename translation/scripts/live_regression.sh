#!/usr/bin/env bash
# Opt-in end-to-end inference test using only pinned public inputs. The model
# is a test dependency, never an application default or a translation rule.
set -euo pipefail
: "${1:?Choose a new directory for the evaluation artifacts}"
if [[ -e "$1" ]]; then echo "Evaluation directory already exists." >&2; exit 64; fi
root="$(mktemp -d)"
server=
cleanup() {
  if [[ -n "$server" ]]; then
    kill "$server" 2>/dev/null || true
    wait "$server" 2>/dev/null || true
  fi
  rm -rf -- "$root"
}
trap cleanup EXIT
fetch() {
  curl --fail --location --proto '=https' --proto-redir '=https' --silent --show-error \
    --retry 4 --retry-all-errors --output "$root/$1" "$3"
  printf '%s  %s\n' "$2" "$root/$1" | sha256sum --check
}

fetch llama.tar.gz 62927c0cfcea705df8f2186c2ccf180957b825a90ab811f158c3c24f7a341894 \
  https://github.com/ggml-org/llama.cpp/releases/download/b13852/llama-b13852-bin-ubuntu-x64.tar.gz
selection="${2:-article}"
case "${3:-qwen3}" in
  qwen3)
    model=Qwen3-4B-Instruct-2507-Q4_K_M
    fetch model.gguf 3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597 \
      https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/a06e946bb6b655725eafa393f4a9745d460374c9/Qwen3-4B-Instruct-2507-Q4_K_M.gguf
    ;;
  qwen35)
    model=Qwen3.5-4B-Q4_K_M
    fetch model.gguf 217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14 \
      https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF/resolve/8d43d974efc48399cb58957ad49c8b26bf5a109c/Qwen3.5-4B-Q4_K_M.gguf
    ;;
  gemma4)
    model=gemma-4-E4B-it-qat-q4_0
    fetch model.gguf 676c35070db6dbe52f93e9c864ee0fba4eddea94b9c875d9cb10daff453fbaee \
      https://huggingface.co/google/gemma-4-E4B-it-qat-q4_0-gguf/resolve/4b4a2c1d584be7264f87aac328a1bc739ce81b6c/gemma-4-E4B_q4_0-it.gguf
    ;;
  *) echo "Expected qwen3, qwen35 or gemma4." >&2; exit 64 ;;
esac

tar -xzf "$root/llama.tar.gz" -C "$root" --strip-components=1
"$root/llama-server" --model "$root/model.gguf" --offline --host 127.0.0.1 --port 18847 \
  --alias "$model" --parallel 2 --ctx-size 32768 --threads "$(nproc)" --temp 0 --seed 405 \
  --cache-ram 384 --ctx-checkpoints 4 \
  --no-webui --poll 0 --reasoning off >"$root/inference.log" 2>&1 &
server=$!
for _ in {1..240}; do
  kill -0 "$server"
  if curl -fs --noproxy '*' http://127.0.0.1:18847/health >/dev/null; then break; fi
  sleep 1
done
curl -fs --noproxy '*' http://127.0.0.1:18847/health >/dev/null
.venv/bin/python -m scripts.public_benchmark --sample "$selection" --model "$model" --output "$1" \
  --assets "$SCISVC_TEST_ASSETS" --bwrap "$SCISVC_TEST_BWRAP"
