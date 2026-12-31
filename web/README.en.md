# AI Conference Papers

[Search papers](https://ai-conference-papers-web.vercel.app/) · [Agent SDK](https://github.com/Violet2726/ai-conference-papers/tree/sdk) · [Optional translation service](https://github.com/Violet2726/ai-conference-papers/tree/services)

[简体中文](README.md) · [Interface and interaction](docs/design-system.md) · [Third-party notices](docs/third-party-notices.md) · [Data disclaimer](docs/data-disclaimer.md)

Find AI conference papers, check their sources, compare candidates and export citations in your browser. No account, model or search backend is required. Choose English or Chinese for the interface. Titles, tracks and presentation names retain their source wording.

## Open the site

Open the [website](https://ai-conference-papers-web.vercel.app/) to start. Install the offline catalog in **Settings → Offline & services** to keep reading without a connection. To run locally, use Git, Node.js 24 and Python 3.12.

~~~sh
git clone --depth 1 --branch frontend https://github.com/Violet2726/ai-conference-papers.git papers-web
cd papers-web
npm ci
npm run build
python -B tools/serve.py --open
~~~

The default address is `http://127.0.0.1:8765/`. Use Ctrl+C to stop. Open the app over loopback HTTP or HTTPS so Web Workers and browser storage are available.

- Paste a title, DOI, source link or paper ID such as `acl-2024-long.585`. ICLR proceedings pages, PDF links and corresponding OpenReview links resolve to the same record. The list and reader mark matching phrases within titles. Try `K2VAE` or `K²VAE` for a name printed with a superscript. Use the magnifying glass to select Title for a phrase, including titles with quotation marks, asterisks or `OR`. Search for `retrieval augmented generation` across fields or use `title:"retrieval augmented generation"` for a phrase in the title. Select an author name for matches across the catalog. Use the author filter to narrow the current results. A name match alone does not establish identity. When the title only explains part of a match, check the highlighted author, topic or abstract.
- Turn on **Expand acronyms** in Filters to include attested long forms of terms such as DPO. Check the expansions above the results. To keep a literal spelling, disable expansion or quote the term in the default search.
- Choose **Explore topics** for a research question. The result can match part of the question in the title, abstract or topic. Expand the summary below the count to inspect the searchable words and missing vocabulary. Filters still apply. Use the default search for strict conditions, quoted phrases and exclusions.
- Choose **Author** to match a name in either order. Unaccented input can find accented spellings. Author links can open in a new tab. Search long bylines by name without losing the original author order. Check the source to distinguish namesakes. Use `author:"Wei Li"` to require the original spelling and order.
- The [pinned catalog](data-version.json) contains 97,150 records from 42 editions of 11 conferences in 2023–2026, including 97,036 abstracts. Select an abstract count or use the abstract availability filter to restrict results. A credited arXiv link opens the corresponding conference paper. Check the linked revision before citing a preprint abstract.
- To search specific editions, choose **Select** under Conferences or **Select editions** in the result filters. Pick ACL 2024 and ICML 2025 to restrict results to those two editions. Select a venue or year for a whole row or column. Use arrow keys to move, Space to select and Tab to leave the table. Applying a selection replaces venue and year filters and keeps the remaining conditions.
- Focus search with Ctrl/⌘ K. With a title focused, press the arrow keys or J/K to move, Space to preview on a wide screen, Enter to read, X to compare and Escape to return. Letter shortcuts are optional. Use the highlighter beside the abstract to switch between all matches and the current match. The arrows move between them. Select a passage to add it to a note with the original TeX. Explicit HTTPS links in abstracts open in a new tab. With history enabled, switch to Conferences or Reading list and use Search to return to the same submitted query, page and paper in this tab. Select the book logo to start a new search. Removing its search leaves only the paper to reopen. Mark a paper as read when you finish it. Filter bookmarks to see the unread ones.
- Compare up to five papers across searches. Focus on abstracts, saved translations, authors or another field. Local notes stay hidden until you choose to show them. If the table scrolls sideways, pin the first paper to keep it in view. Open a title to read in selection order and return to the comparison. Copy a plain text reference for a single paper or export BibTeX, RIS, CSL JSON, CSV or JSONL. Share a search or open a public `review` file to identify repeated, missing or out-of-scope items. A snapshot change requires an explicit rerun. Opening a review never adds items to your library automatically.
- Choose **Open a review** under **More** or in the reading list sidebar. Check each match against the source query in file order. Exporting the filtered review includes the original public query and the selected IDs. The file note and the local filter text stay out of the new file. A comparison spanning multiple queries yields an ID selection without a query restriction.

## Personal data and optional services

Search your reading list by title, author, conference, year or note. Choose See match in note to jump to the matching text or use the Notes section to see excerpts. Open a matching passage to edit it or download the filtered notes as Markdown with source details. Public exports and reviews omit personal notes. Clearing history removes visits and reading positions while keeping deliberate read marks.

**Guest library** works without sign-in. The catalog, filters, comparisons and offline tools are public. Guest records stay in IndexedDB for this browser and origin. Adding a personal tag also bookmarks that paper. Search tags in the reading list.

**Account library** is available from the account icon or **Sign in** on the mobile navigation bar. The first verified email code creates an account. Bookmarks, notes, tags, reading state, searches and saved abstracts sync across devices. Offline edits queue locally. Reconnect, return to the page or use **Sync now**. Compare conflicting notes before choosing which version to keep. **Import guest records** copies missing records without replacing account data.

**Export and account controls** in My account offers data export, sign-out across devices, and permanent app data removal after email verification. The export includes model settings and a job and file inventory. Download PDFs separately. Keys stay private. Descope keeps the email sign-in identity.

Before changing browsers or clearing data, export an unencrypted private backup from **Settings → Data & backup**. Include translations only if you want them in the file. Large backups split into independently restorable parts. Check the paper, search and translation counts before restoring. Only missing records are added. Download unsaved drafts separately. A temporary session ends when you close the tab.

The complete site can be served from a local machine without internet access. In a production build, Settings also offers a verified offline installation for use when the server is unavailable. Keep the tab open during installation. You can close Settings and use the download icon to check progress or pause. Use Check site version to compare the installed app and catalog with the serving site without replacing them. Update offline copy reuses verified files and supports pause and resume. It needs temporary space and keeps the current version until the replacement passes validation. Reload to use it. Verify local files runs without a connection and checks all files, search and paper details. Reconnect to repair damaged files. Removing the offline copy preserves personal data. Browsers may reclaim storage.

Translation is optional. Check the service, operator, provider, model, price, retention and content before submitting. The browser keeps self-hosted service tokens in tab memory. PDF upload and model submission require separate confirmation. The browser keeps the local filename out of requests. It identifies the most recent upload in this tab by its receipt. After reconnecting, check the page count and fingerprint. Reconcile missing replies by checking the receipt before submitting again. Providers may charge fees. Always verify claims and figures against the original.

Close the translation dialog to keep reading. This tab follows the last running job you opened. Use the progress control to return to the job. On phones you can also open **Translate** in the bottom bar. Status checks pause while the tab is hidden and resume after a temporary connection loss. Only progress is requested again. Find other jobs in **Job history**.

A single search result and its paper reader list available PDFs by source and page range, with complete proceedings copies first. For comparable ranges, preprints follow other linked copies. Choose between model configurations and dates when several versions exist. Page revisions remain separate. Preprints show an identified arXiv version when available. Cloud PDF filenames include the page range, profile version and job creation time (UTC).

Sign in and open **Reading list → Translations → PDF** to find available files by title, author, venue or model. Open a title for its job details and review notes, or read and keep the PDF directly from the list.

The reader verifies length and SHA-256 before opening the PDF. Open the document outline to jump to sections, figures, tables and numbered equations. The browser prefers publisher bookmarks and can detect printed labels locally. Some entries may be missing. Equation previews show the original page image. Partial translations display source page numbers. Follow a citation or jump, then return to the previous view. Press Ctrl/⌘ + F to find text throughout the PDF. Enter and Shift + Enter move between matches. Escape closes search. Select text in a linked paper to add it to your notes with its source page, edition and translation attribution.

Choose **Review** to check this page or jump to a flagged source page. Excerpts map source numbers to the corresponding PDF page. **Back** returns to where you were. **Check continuity** identifies passages translated separately. Experimental templates and examples with underlines and strikethroughs can retain their original wording alongside the translated caption and surrounding text.

On phones, **Read** places the left column before the right and keeps spanning artwork together. Side-by-side figures with separate numbered captions and a clear gap can be read individually. Wide prose and captions wrap only at verified glyph boundaries clear of ink and links. When each term and definition clearly share a ruled row, the definition follows the term. In a table with distinct text columns, double-tap a cell to fit its column, then double-tap again to return. Complex equations and ambiguous regions retain their layout. In a bilingual PDF, tap **Source** or **Target** to compare the same page. Use **Full** to inspect the original layout, double-tap a diagram or pinch to zoom. Swipe horizontally to turn pages. The previous page stays visible until the next view is ready.

With history enabled, your account syncs the page number and the position within the page. Both formats of the same job can resume there. The home page and results list reopen the last copy when available. A new excerpt can start at the full text's page when it falls in range. Excerpts and page revisions keep their own positions. Submission times distinguish copies with the same source, page range and model profile.

Choose **Read side by side** for the source and machine-translated abstracts. In a narrower column, switch between the two at approximately the same reading position. Sentences are not individually aligned. Translated excerpts are labeled in your notes. Printing keeps the original only.

Find saved title and abstract translations offline in **Reading list → Translations**. Expand a title to read it or choose **Compare with original** to open the source. Paired reading requires a matching source title and abstract. Deleting the service job leaves the local copy intact.

## Connect a translation service

**Cloud translation** is available after email sign-in. Select **Translate → Cloud** from a paper or **Translate** from the mobile navigation bar. Readers need no local server or Vercel account.

1. Check the provider’s public HTTPS base URL. Supply the corresponding API key and a Chat Completions model ID. Pick a listed model or enter its ID. Testing uses the provider and may incur charges. Saving a profile makes no model call.
2. The account stores encrypted keys by default. Choose a default model, replace or clear a key, or supply a key for just one job. A one-job key is encrypted for execution and removed on termination. Changing the base URL requires a new key.
3. Translate the title and abstract, selected pages or the entire paper. The publisher copy is preferred. If access is restricted, open the paper normally, download it and choose **Continue with upload**. A linked PDF is checked against the catalog title. A versioned arXiv preprint requires an explicit choice and may have different pagination.
4. Confirm the model, material and charges. Check the receipt if the response is lost. After acceptance you may close the browser. **Job history** shows page ranges, blocks processed, model usage and downloads. Review provider billing before resuming an uncertain request.
5. Account data and history persist. PDF files expire after seven days unless you keep them. Set the default in **My account** or choose per translation. Manage independent uploads under **All jobs**.

**Self-hosted** remains available with a service address and client token. For the optional cloud deployment see [the operator guide](docs/cloud.md).

PDF jobs start with the operator’s request, token and time limits. Preview one or two pages first. Expand **Limits** to reduce them. If the provider has registered rates, you can also set a cost ceiling. Each model request reserves capacity in advance, so a job can stop before reported usage reaches the limit. Completed calls can still incur charges.

**Already have a service address and client token?** Choose **Translate** in the upper right, or **More → Translation and jobs** on smaller screens. Enter the service origin, such as `http://127.0.0.1:8000`, without a `/v1` path. Select **Check service**. Verify the address and capabilities, enter the client token issued by that service, and select **Connect**. Confirm the site and the local service before allowing local network access.

**Setting up a personal service for the first time?** On Linux or WSL use [uv](https://docs.astral.sh/uv/getting-started/installation/) with Python 3.12. Only one Python version is needed.

```sh
git clone --branch services --single-branch https://github.com/Violet2726/ai-conference-papers.git papers-service
cd papers-service
uv sync --locked --no-dev --python 3.12
test -f .env || cp .env.example .env
```

Edit `.env` before starting the service.

- **Reader access.** The default origin is the portable reader at `http://127.0.0.1:8765`. To allow the [hosted reader](https://ai-conference-papers-web.vercel.app/) as well, use the setting below after verifying that you trust that site. Keep only the origins you use. Omit trailing slashes.
- **Model.** Configure `PROVIDERS` for a [local model](https://github.com/Violet2726/ai-conference-papers/blob/services/README.en.md#register-a-local-model) or [hosted model](https://github.com/Violet2726/ai-conference-papers/blob/services/docs/operations.md#optional-hosted-provider) with the actual address and model name. An empty list disables translation. Use the service token to connect. A model key, if required, is entered separately when submitting a task.

```dotenv
CORS_ORIGINS=http://127.0.0.1:8765,https://ai-conference-papers-web.vercel.app
```

Run the commands below once. Store the client token privately when it appears. Keep the terminal open and return to the connection steps above. For later starts, use only the last command. Restart after configuration changes.

```sh
.venv/bin/scisvc doctor
.venv/bin/scisvc create-client --label reader
.venv/bin/scisvc serve
```

If the check fails, open the [readiness endpoint](http://127.0.0.1:8000/readyz) on the service host. If it is ready, check the browser's local network permission, allowed origins and configured providers. PDF translation requires [additional setup](https://github.com/Violet2726/ai-conference-papers/blob/services/README.en.md#add-documents). Third-party providers may charge for requests. Check the document, provider and budget before submitting.

## Build and verify

Use Git and Node.js 24 with npm. The `sdk` branch provides the Agent SDK and immutable catalog. The `services` branch exposes the optional translation API. The site runs independently of both checkouts.

```sh
npm ci
npm run dev
```

The browser worker parses queries, ranks results, explains hits and renders bibliographies locally. The same module runs offline. The SDK-built WebAssembly file and license notices in `vendor/` keep Rust out of the web deployment toolchain. Update both from the `confpapers-wasm` artifact of Offline catalog at the revision in `data-version.json`. CI reproduces both files and compares them byte for byte.

The first start or build fetches the pinned SDK commit with Git. Later builds reuse the local snapshot. To prepare for an offline build using an existing SDK, run `npm run catalog -- /path/to/confpapers/data` before starting. The build validates the pin, SHA-256 digests, lengths and record counts, and stages only public site files in `.catalog/`. The original input can be removed after staging. Verify the source revision and manifest before changing the pin.

```sh
npm run check
npm run build
python3 -B tools/serve.py --check
npm run preview
```

Use `npm run dev:demo` or `npm run build:demo` with the three synthetic test papers. A standard build stops when the pinned catalog is unavailable.

For a static site with self-hosted translation, deploy `dist/` at a dedicated HTTPS origin. Accounts and cloud jobs require the Functions in `api/` and the modules in `server/`. Follow the [deployment guide](docs/cloud.md). Preserve relative paths. Serve `.json.gz` as raw `application/gzip` and `.bin` as `application/octet-stream` with byte ranges enabled. Do not transform or apply `Content-Encoding` to either. Each SDK block appears once in the published site. Online reads request ranges of the same immutable packs that the offline installer downloads and verifies. Revalidate the HTML entry point, `catalog.json`, `offline.json` and `offline.js`. Content-addressed files can be cached long-term. Vercel builds the `frontend` branch with `npm run build`. On a cache miss, Git fetches the exact SDK commit in `data-version.json` at depth one. The build reads only the catalog, SDK pin and withdrawal list. It checks the revision, active snapshot, manifest and every browser data block.

After a build, run `npx playwright install --with-deps chromium firefox webkit` followed by `npm run test:e2e -- --workers 1`. CI uses Python 3.12 to start the local server. Use `ACP_OFFLINE_ALL=1` for full offline checks in all engines. For SDK parity, point `ACP_CONTRACTS` at the directory containing the corresponding `*-expected.json` files and set `ACP_SUITE`. `ACP_DATA` and `ACP_PIN` override build inputs for controlled integration tests. For local translation tests, point `ACP_DATA` at the full catalog used for the build and `ACP_TEST_SERVICE` at the service checkout with `.venv` and `scripts.local_session`. PDF tests also use `ACP_TEST_ASSETS` and `ACP_TEST_BWRAP`. The service generates a sample that matches its fixed responses. The browser uses a temporary identity to verify upload, translation and download.

See [MIT](LICENSE) and the [third-party notices](docs/third-party-notices.md) and [data use](docs/data-disclaimer.md) for code and data provenance.

## Browser checks

The demo and full catalog builds run independently in Chromium, Firefox and WebKit. Run `npm ci`, `npm run check` and `npm run build` with Node 24 and Python 3.12+. Install the Playwright browsers and set `ACP_OFFLINE_ALL=1` before `npm run test:e2e` for full offline coverage. The full catalog checks compare the built worker with `tests/production.json.gz` generated by the matching SDK. The frontend and services branches also run a [joint Chromium check](https://github.com/Violet2726/ai-conference-papers/blob/services/.github/workflows/system.yml) with the pinned catalog, standalone service and isolated PDF engine. Its fixed replies verify the workflow. Translation quality needs separate model and paper trials. See [verification](README.md#部署和测试).
