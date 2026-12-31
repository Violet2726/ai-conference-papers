#!/usr/bin/env bash
# Opt-in end-to-end inference test using only pinned public inputs. The model
# is a test dependency, never an application default or a translation rule.
set -euo pipefail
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
pages=()
case "${2:-article}" in
  article)
    model=Qwen3-4B-Instruct-2507-Q4_K_M
    paper=acl-2023-short.133
    title="LI-RAGE: Late Interaction Retrieval Augmented Generation with Explicit Signals for Open-Domain Table Question Answering."
    authors="Weizhe Lin, Rexhina Blloshmi, Bill Byrne, Adrià de Gispert and Gonzalo Iglesias."
    url=https://aclanthology.org/2023.acl-short.133/
    year=2023
    fetch model.gguf 3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597 \
      https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/a06e946bb6b655725eafa393f4a9745d460374c9/Qwen3-4B-Instruct-2507-Q4_K_M.gguf
    fetch paper.pdf d4e9e7ebb223af1fcdb4933e9a177e62a304647576984bcba6615bd6212b2358 \
      https://aclanthology.org/2023.acl-short.133.pdf
    ;;
  range)
    model=Qwen3.5-4B-Q4_K_M
    paper=acl-2025-long.502
    title="Uni-Retrieval: A Multi-Style Retrieval Framework for STEM’s Education."
    authors="Yanhao Jia, Xinyi Wu, Li Hao (Hao Li in the paper), Qinglin Zhang, Yuxiao Hu, Shuai Zhao and Wenqi Fan."
    url=https://aclanthology.org/2025.acl-long.502/
    year=2025
    pages=(--pages 4 7)
    fetch model.gguf 217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14 \
      https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF/resolve/8d43d974efc48399cb58957ad49c8b26bf5a109c/Qwen3.5-4B-Q4_K_M.gguf
    fetch paper.pdf db94931982d58ca9ab25842bf03a4a710fe4b555bd4c24ac2dfbf9b86ca78dbc \
      https://aclanthology.org/2025.acl-long.502.pdf
    ;;
  statistics)
    model=gemma-4-E4B-it-qat-q4_0
    paper=acl-2023-short.44
    title="On the Interpretability and Significance of Bias Metrics in Texts: a PMI-based Approach."
    authors="Francisco Valentini, Germán Rosati, Damián Blasi, Diego Fernandez Slezak and Edgar Altszyler."
    url=https://aclanthology.org/2023.acl-short.44/
    year=2023
    fetch model.gguf 676c35070db6dbe52f93e9c864ee0fba4eddea94b9c875d9cb10daff453fbaee \
      https://huggingface.co/google/gemma-4-E4B-it-qat-q4_0-gguf/resolve/4b4a2c1d584be7264f87aac328a1bc739ce81b6c/gemma-4-E4B_q4_0-it.gguf
    fetch paper.pdf b37ebd9db0c44bb85c37cb3034de46ce4275963a8affe3a86919a7506bd0258d \
      https://aclanthology.org/2023.acl-short.44.pdf
    ;;
  *) echo "Expected article, range or statistics." >&2; exit 64 ;;
esac

tar -xzf "$root/llama.tar.gz" -C "$root" --strip-components=1
"$root/llama-server" --model "$root/model.gguf" --offline --host 127.0.0.1 --port 18847 \
  --alias "$model" --parallel 2 --ctx-size 32768 --threads "$(nproc)" --temp 0 --seed 405 \
  --no-webui --poll 0 --reasoning off >"$root/inference.log" 2>&1 &
server=$!
for _ in {1..240}; do
  kill -0 "$server"
  if curl -fs --noproxy '*' http://127.0.0.1:18847/health >/dev/null; then break; fi
  sleep 1
done
curl -fs --noproxy '*' http://127.0.0.1:18847/health >/dev/null
out="$1"
mkdir -p "$out"
cat > "$out/SOURCES.txt" <<ATTRIBUTION
Unreviewed automatic Chinese translations for evaluation. Errors may be present.
$title
$authors
© $year Association for Computational Linguistics. $url
CC BY 4.0 https://creativecommons.org/licenses/by/4.0/
Changes include machine translation, reflow and a side-by-side layout.
checkpoint.json contains unreviewed model replies for the credited paper, keyed by
digest for offline diagnosis. It includes rejected translations and incomplete phrases.
The summary sources and their authors are listed in references.json in test order.
$model, llama.cpp b13852. No model weights included.
ATTRIBUTION
.venv/bin/python -c 'import json; from scripts.test_support import reference_papers; print(json.dumps([{k:p[k] for k in ("paper_id","authors","source_url","title","abstract")} for p in reference_papers()], ensure_ascii=False,indent=2))' >"$out/references.json"
.venv/bin/python -m scripts.live_acceptance --port 18847 --model "$model" --output "$out" \
  --pdf "$root/paper.pdf" --assets "$SCISVC_TEST_ASSETS" --bwrap "$SCISVC_TEST_BWRAP" \
  --paper-id "$paper" "${pages[@]}" --confirm-rights --record-benchmark
