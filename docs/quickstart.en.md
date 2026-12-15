# Quickstart

[中文](quickstart.md) | English

AI Conference Papers indexes 97,155 main-track papers from 11 CCF-A conferences, 2023–2026. One corpus, two entrances: people search on the web, agents search in code. Pick the route that matches your goal; each one stands alone.

![AI Conference Papers home](https://raw.githubusercontent.com/Violet2726/ai-conference-papers/frontend/docs/images/home.png)

| Goal | Route | Installs needed |
|---|---|---|
| Search papers, read abstracts, keep a reading list | [Route 1: use the website](#route-1-use-the-website) | none |
| Work offline, or hack on the frontend | [Route 2: run the frontend locally](#route-2-run-the-frontend-locally) | Python 3.10+ |
| Translate titles, abstracts, or full PDFs | [Route 3: add the translation service](#route-3-add-the-translation-service-byok) | Python 3.12 + uv, or Docker |
| Let an agent / script search papers | [Route 4: Python SDK](#route-4-python-sdk-agent-search) | Python 3.10+ |

The repository has three independent branches (`main` for data and the SDK, `frontend` for the website, `services` for translation) with disjoint histories. Clone the branch you need; do not merge branches.

## Route 1: use the website

Open <https://ai-conference-papers-web.vercel.app/>. No account needed. Load paper shards by venue and year, then search titles, authors, abstracts and research topics. Filtering, comparison (2–5 papers), reading lists, personal notes and BibTeX/RIS/CSV export all run in your browser; notes and lists stay on your device.

Search uses the original academic metadata and English terms; Chinese query terms are not supported, so English keywords work best.

## Route 2: run the frontend locally

Requires Python 3.10+. No Node, no build step.

```bash
git clone -b frontend https://github.com/Violet2726/ai-conference-papers.git acp-frontend
cd acp-frontend
python tools/update_data.py
python -m http.server 8765 --bind 127.0.0.1 --directory .
```

Open <http://127.0.0.1:8765/>. `tools/update_data.py` downloads and verifies the 42 data shards (about 52 MB) pinned in `data-version.json` into a local `assets/data/`; after that it works offline. Re-run it to update the data.

## Route 3: add the translation service (BYOK)

Translation is an optional self-hosted service: you supply the model endpoint and API key. The project provides no model credits and no shared translation database. The website itself runs no model, and search/reading never depend on the translation service.

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/getting-started/installation/) (or Docker, below).

```bash
git clone -b services https://github.com/Violet2726/ai-conference-papers.git acp-services
cd acp-services
uv sync --locked --group dev
uv run scisvc create-client --label researcher
```

The token printed by `create-client` is **shown only once**; save it now. Then start the service with the token in the environment:

```powershell
# Windows PowerShell
$env:SCISVC_CLIENT_TOKEN="paste the token from the previous step"
uv run uvicorn scisvc.app:app --reload
```

```bash
# macOS / Linux
SCISVC_CLIENT_TOKEN="paste the token from the previous step" uv run uvicorn scisvc.app:app --reload
```

Docker route: copy `.env.example` to `.env`, run `docker compose up --build -d`, then create a token with `docker compose exec services scisvc create-client --label lab-member`. Compose binds to `127.0.0.1:8000` by default.

Next, open the website (the [hosted site](https://ai-conference-papers-web.vercel.app/) or your local frontend from Route 2), open the translation panel, and fill in three things:

1. Service URL: `http://localhost:8000`
2. Client token: the token from `create-client` above
3. Model endpoint and API key: your own (any OpenAI-compatible API)

Once connected, you can translate titles and abstracts, or submit a full PDF from a paper's reading page and get bilingual / Chinese PDFs back. Common pitfalls:

- **CORS**: by default only the hosted site and `localhost:3000` are allowed. If you connect from a local frontend (`127.0.0.1:8765`), add that origin to the service's `CORS_ORIGINS` environment variable (or `.env`) and restart. Connecting from the hosted site needs no change.
- **Chrome local-network permission**: when the hosted site reaches `localhost:8000` on your machine, the browser may ask for local network access; allow it.
- **Keys are not stored**: the client token and model API key live only in the current browser tab's memory. Refreshing or closing the tab means entering them again. That is deliberate, not a bug.
- **Cost**: translation spends your own model credits. A full PDF typically takes several hundred thousand tokens; verify with a title/abstract first.
- Translation quality is not semantically verified sentence by sentence; check technical meaning and terminology against the original.

## Route 4: Python SDK (agent search)

`confpapers` uses only the Python standard library and searches metadata and abstracts (BM25 ranking). It does not read PDF full text.

```bash
pip install git+https://github.com/Violet2726/ai-conference-papers.git
python -m confpapers search "multi-agent debate" -y 2025-2026
```

Or clone and run in place: `git clone --depth 1 https://github.com/Violet2726/ai-conference-papers.git`, then the same `python -m confpapers ...` inside the repository. Data downloads on demand, is SHA-256 verified, and is cached locally as an immutable snapshot. See the [main branch README](../README.en.md) for the Python API (`load` / `get` / `search` / `facets` / `iter_papers`) and export formats (BibTeX / CSV / Markdown / JSONL).

## FAQ

**The site loads but search finds nothing?**
Load shards by venue and year first (the "选择检索范围" picker on the home page). Use English query terms; titles, abstracts and topics support BM25 ranking and stemming.

**The translation panel cannot reach my local service?**
Check in order: is the service running (<http://localhost:8000/healthz> should respond in a browser); is the service URL exactly `http://localhost:8000`; with a local frontend, does `CORS_ORIGINS` include your frontend origin; did Chrome deny local network access (re-allow it in site settings).

**I lost my token. Now what?**
Tokens are shown once and cannot be recovered. Run `uv run scisvc create-client --label researcher` again for a new one; task history under the old token does not carry over.

**How often is the data updated?**
See the snapshot date in the [main branch README](../README.en.md) data table. Updates are harvested and validated manually, then published as a new pinned snapshot; the website and SDK never change silently under you.

**Does translation send papers to a third party?**
Content goes only to the model provider you configured, never through any project server; the service itself runs on your machine.

**Can I use this commercially or build on it?**
Code is licensed per branch: MIT for `main` and `frontend`, AGPL-3.0-only for `services` (PDF engine). Paper titles, abstracts and PDFs belong to their authors and publishers and are not covered by the code license.
