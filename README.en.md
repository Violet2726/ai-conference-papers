# AI Conference Papers

[中文](README.md) | English

[Open the website](https://ai-conference-papers-web.vercel.app/) · [Quickstart](https://github.com/Violet2726/ai-conference-papers/blob/main/docs/quickstart.en.md) (local run and translation setup)

![AI Conference Papers home](docs/images/home.png)

Search 97,155 main-track papers from 11 CCF-A conferences, 2023–2026: load by venue and year, keyword search, filtering, comparison, reading lists and notes, citation export — all in your browser, no account needed.

Search paper metadata and abstracts, filter results, compare papers, build a reading list and export references. The browser loads data by venue and year on demand. Your reading list and comparison selections survive reloads and are shared across tabs. Search and reading work independently of the optional translation service.

The reader caches translated titles and abstracts locally by paper ID and source text. Side-by-side reading displays the complete Chinese translation and English source as separate blocks; it does not infer semantic alignment from matching sentence counts. Notes stay on the device until you delete them. Clearing all notes requires confirmation with a paper count. Topic, track and presentation filters are multi-select (any value within a group, all groups together), and the count beside an option is exactly what adding it contributes; venue and year stay single-select, matching the loaded-range identity. Search, filters, counts and ranking use original metadata and English research terms, excluding notes and cached translations.

Reconnect to the same Services instance with the same client identity to recover recent PDF tasks in the reader. Retrying a failed task restores only the output formats, page range, source type and model name. Select the source again and confirm the current endpoint, limits and API key before submitting. Download names identify the paper, range and format. Services controls task and file retention. Client tokens and model keys stay in the current tab’s memory.

## Three independent branches

- [`main`](https://github.com/Violet2726/ai-conference-papers/tree/main) maintains the authoritative metadata, collection, validation, releases, schema and Python SDK.
- [`frontend`](https://github.com/Violet2726/ai-conference-papers/tree/frontend) serves the production website from an immutable main snapshot.
- [`services`](https://github.com/Violet2726/ai-conference-papers/tree/services) provides optional self-hosted paper translation through the [HTTP API](https://github.com/Violet2726/ai-conference-papers/blob/services/docs/frontend-integration.md).

Keep histories, dependencies, tests and CI separate. Share data snapshots and API contracts without copying or merging application code between branches.

## Run locally

Use Python 3.10 or later. The site uses HTML, CSS, ES modules and a Web Worker without a JavaScript bundler.

```bash
python tools/update_data.py
python -m http.server 8765 --bind 127.0.0.1 --directory .
```

Open <http://127.0.0.1:8765/>. The updater reads the main commit and manifest SHA-256 from [data-version.json](data-version.json), verifies the manifest, shards and record counts, then generates compressed assets. Keep `assets/data/` and `assets/manifest.json` out of Git.

The [sync-from-main workflow](https://github.com/Violet2726/ai-conference-papers/blob/main/.github/workflows/sync-from-main.yml) pins a single snapshot, validates affected consumers and updates each branch independently. An unchanged digest skips consumer builds and commits. The site uses the schema and dataset maintained on main.

## Development and checks

Run the HTTP server in a separate terminal during browser checks.

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
node --test tests/*.test.mjs
python -m http.server 8765 --bind 127.0.0.1 --directory .
python -m tests.check_fixture --browser chromium
python -m tests.check_frontend --browser chrome --full
python -m tests.check_frontend --browser chrome --performance
```

CI runs Python and JavaScript tests, builds the pinned snapshot, checks the full product and performance budgets in Chromium, and runs browser fixtures in Chromium, Firefox and WebKit. Fixture results are separate from full-data checks. Browser emulation cannot measure real-device performance.

## Deployment

Vercel deploys `frontend` to production; `dev/muse-frontend` produces Preview deployments only. The build runs `python3 tools/update_data.py && python3 tools/package_site.py` to verify the snapshot and package the entry page, modules, math assets and shards. Only `dist/` is published. See `vercel.json` and `tools/should_deploy.py` for deployment filters, caching and security headers.

## Data and licensing

See the [schema](https://github.com/Violet2726/ai-conference-papers/blob/main/schema/paper.schema.json) and [field guide](https://github.com/Violet2726/ai-conference-papers/blob/main/docs/schema.md) for stable IDs, venues, years, fields and PDF sources. Authors and publishers retain rights to paper content and metadata.

Code and documentation use the [MIT license](LICENSE). KaTeX and its fonts retain their upstream licenses. See [third-party notices](docs/third-party-notices.md).
