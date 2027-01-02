#!/usr/bin/env bash
# Use the browser binaries, fonts and system libraries of one published
# Playwright release. Node and all project dependencies still come from CI.
set -euo pipefail
cd "$(dirname "$0")/.."
image=mcr.microsoft.com/playwright:v1.65.2-noble@sha256:d25b33f3d4d72b7cdc149823ebe8ced8df5d9cd2ceb543cfc92e1bfac071d2e5
version=$(node -p "require('playwright/package.json').version")
if [[ "$image" != *":v$version-noble@sha256:"* ]]; then
  echo "Pin the Microsoft Playwright v$version Noble image before running browser checks." >&2
  exit 1
fi

# Only the account suite needs the runner's loopback PostgreSQL service.
# Do not forward DATABASE_URL or any of the runner's credentials.
accounts=()
if [[ "${VITE_ACCOUNTS:-}" == 1 ]]; then
  : "${ACP_TEST_DATABASE_URL:?Missing test database}"
  accounts=(--network host -e VITE_ACCOUNTS -e ACP_TEST_DATABASE_URL)
fi
exec docker run --rm --init --shm-size 1g --user "$(id -u):$(id -g)" \
  --mount "type=bind,source=$(cd .. && pwd),target=/work" \
  --mount "type=bind,source=$(command -v node),target=/usr/local/bin/node,readonly" \
  --workdir /work/web -e HOME=/tmp -e CI -e GITHUB_SHA -e ACP_OFFLINE_ALL \
  -e ACP_DATA=/work/paperdata/release "${accounts[@]}" "$image" \
  ../node_modules/.bin/playwright test --workers 2 --forbid-only "$@"
