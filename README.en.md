# AI Conference Papers

[Search papers](https://ai-conference-papers-web.vercel.app/) · [中文](README.md) · [Catalog](paperdata/release/manifest.json) · [Coverage](docs/sources.md) · [Queries and evidence](docs/schema.md) · [Reproduction](docs/maintenance.md)

Find a paper, inspect the matching text and its source, and read the original alongside a translation. The public catalog works without an account. Web and iPhone share private library entries, model settings, translation jobs and documents through the same account.

| Start here | Build or distribution |
| --- | --- |
| [Web](web/README.en.md) | Run `npm ci && npm run dev` at the repository root. Production files go to `web/dist`. |
| [iPhone](ios/README.md) | A native iOS 26 reader with on-demand catalogs and documents. Separate device and simulator builds. |
| [Agent SDK and CLI](confpapers/AGENT.md) | Install the Python wheel for your platform and work offline. |
| [Translation engine](translation/README.md) | Build independently in `translation/`. PDF processing is optional. |

The [core](core/) runs retrieval, ranking, evidence location and layout analysis in native, WebAssembly and Python builds. Web and iPhone also share the same validation of sync receipts and three-way conflict resolution. [Paper data](paperdata/) compiles, verifies and publishes indexes from source records. The [cloud](cloud/) owns authentication, sync, storage and job coordination through the [API](api/). [Shared contracts](contracts/) have no UI dependencies. These components change together in one commit and [build independently](tools/impact.py).

## Offline search for agents

The Python SDK and CLI let agents find conference papers, verify sources and hand an ordered list to a researcher. The wheel includes the offline catalog and the native search core shared with the browser and iOS. No other Python runtime dependencies, account, remote search process, model or telemetry.

### Start with a verified collection

Sign in to GitHub and choose a green `dev/monorepo` commit in [GitHub Actions](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ci.yml?query=branch%3Adev%2Fmonorepo). Unzip the `confpapers-*` artifact for your system. In that directory, use a regular CPython 3.12+ virtual environment. Installation, verification and the first query all work offline.

~~~sh
python -m pip install --force-reinstall --no-index --find-links . confpapers
python -m confpapers status
python -m confpapers search '"retrieval augmented generation"' --edition acl/2023 --limit 5
python -m confpapers get acl-2023-short.133 --fields title,authors,abstract,url,evidence
~~~

Choose `windows-2025` for Windows x64 or `windows-11-arm` for Windows ARM64. Use `macos-26` for Apple Silicon or `macos-26-intel` for Intel. Linux requires glibc 2.34+ and uses `ubuntu-24.04` for x86_64 or `ubuntu-24.04-arm` for ARM64. Each artifact includes SHA256SUMS. Work outside the source checkout. Repeat the install command from the new artifact and run `python -m confpapers verify` after an upgrade. For source builds see [maintenance](docs/maintenance.md).

The example restricts the search to 1,075 ACL 2023 long and short papers. The phrase matches 2 papers. Without quotes, the three terms can be in different fields and there are 5 hits. Omit `--edition` to search every conference.

For a research question, use `--explore` to rank partial matches in titles, abstracts and topics. For multiword questions, related forms that often occur together in papers can improve a match’s rank. Structured filters still apply. Leave the flag off for a strict search with phrases, exclusions or Boolean operators.

~~~sh
confpapers search --explore "How can retrieval help question answering?" --venue ACL --fields title,match
confpapers search 'ScanNet++' --venue ICCV
confpapers search --author 'Bernhard Scholkopf' --fields title,authors,match
~~~

Data lives in `paperdata/release/` and its manifest pin in `paperdata/pin.json`. Queries verify the blocks they read. To validate the whole catalog and locate a paper from a different venue, run the following commands.

~~~sh
confpapers verify
confpapers search '"high dimensional spheres"' --edition iclr/2023
~~~

The catalog spans **97,150 records from 42 editions of 11 conferences** in 2023–2026. Of these, **97,035 include an abstract**. Search the rest by title, author or identifier. Use `--with-abstract` for candidates with text. Check `status --detail` for coverage and publication status. PDF text is outside the search scope.

For a title copied from a bibliography, use `--title` in search, link or export. It treats punctuation and words such as OR as part of the title text. See the [Python and CLI examples](docs/quickstart.en.md).

~~~sh
confpapers search --title "Back to the Future: Toward a Hybrid Architecture for Ad Hoc Teamwork"
confpapers search DPO --expand --fields title,match --limit 5
~~~

## Use from an agent

~~~python
from confpapers import Catalog, Query

with Catalog.open() as db:
    q = Query(q='"retrieval augmented generation"', editions=["acl/2023"])
    page = db.search(q, limit=5)
    print(page.snapshot, page.scope, page.total)
    ids = [hit.id for hit in page.items]
    if ids:
        details = db.get_many(ids, fields=["title", "authors", "abstract", "url", "evidence"])
        for item in details.items:
            if item.status == "ok":
                print(item.record.title, item.record.url)
        db.export(q, "review.json", "review", selected_ids=ids)
        print(db.review_link(q, paper=ids[0]))
~~~

Use `confpapers schema search` to discover the input and output types, then pass JSON to `confpapers search --input -`. A search defaults to ten short results. The byte budget covers the whole compact response. Continue with the returned cursor and the same query, fields and facets. A lookup preserves order and repeated IDs. Missing entries have individual statuses. See the [command examples](docs/quickstart.en.md) for errors and recovery.

Share a review file or append the public fragment returned by `link` to a matching web deployment. The recipient must have the identical snapshot. Use `bibtex`, `ris`, `csl-json`, `csv` or `jsonl` for other tools. Each file gets a separate receipt. User notes and credentials are outside this product.

## Boundaries and licensing

The [MIT license](LICENSE) covers the SDK and clients. The [translation engine](translation/LICENSE) uses AGPL-3.0-only. Follow `evidence.abstract.locator` to the text source. A separate `evidence.preprint` link identifies a related revision. Check the publication before citing a claim. See [coverage and limits](docs/sources.md) and [attribution](docs/data-disclaimer.md).

Hosted translation is optional and subject to the provider’s terms and fees. The SDK searches offline and sends no papers to a model. Report corrections with the public ID, snapshot and source through the [project issue tracker](https://github.com/Violet2726/ai-conference-papers/issues).
