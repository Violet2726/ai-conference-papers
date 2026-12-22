# AI Conference Papers

[Search papers](https://ai-conference-papers-web.vercel.app/) · [SDK and offline catalog](https://github.com/Violet2726/ai-conference-papers/releases/tag/data-2026.12.22) · [Web source](https://github.com/Violet2726/ai-conference-papers/tree/frontend) · [Optional translation service](https://github.com/Violet2726/ai-conference-papers/tree/services)

[中文](README.md) · [Agent guide](confpapers/AGENT.md) · [Contract](docs/schema.md) · [Rebuild a release](docs/maintenance.md)

The default `sdk` branch provides the Python library, CLI and offline catalog for agents. Find conference papers offline, verify the source, and hand the same ordered candidates to a researcher. The Python library and CLI use only the standard library at runtime. No account, remote search process, model, payment or telemetry is required.

## Start with a verified collection

**The source checkout and wheel both contain the complete catalog.** Use Python 3.12 or later. Run `python -m confpapers` from the source root or install the [current wheel](https://github.com/Violet2726/ai-conference-papers/releases/download/data-2026.12.22/confpapers-2026.12.22-py3-none-any.whl) into a new virtual environment.

~~~sh
python -m pip install --no-index ./confpapers-2026.12.22-py3-none-any.whl
confpapers status
confpapers search '"retrieval augmented generation"' --edition acl/2023 --limit 5
confpapers get acl-2023-short.133 --fields title,authors,abstract,url,evidence
~~~

The example restricts the search to 1,075 ACL 2023 long and short papers. The phrase matches 2 papers. Without quotes, the three terms can be in different fields and there are 5 hits. Omit `--edition` to search every conference.

Data lives in `confpapers/data/` and its manifest pin in `confpapers/pin.json`. Queries verify the blocks they read. To validate the whole catalog and locate a paper from a different venue, run the following commands.

~~~sh
confpapers verify
confpapers search '"high dimensional spheres"' --edition iclr/2023
~~~

The bundled catalog spans **97,150 records in 42 editions of 11 conferences**, 2023–2026. This is a bounded catalog. **20,330 abstracts** come from the official ACL and ICML volumes. Other abstracts are withheld pending rights evidence or missing from the source. Search covers metadata and cleared abstracts. Full papers stay at their source. Check `status --detail` for coverage and gaps, including schedule-only admissions.

For a title copied from a bibliography, use `--title` in search, link or export. It treats punctuation and words such as OR as part of the title text. See the [Python and CLI examples](docs/quickstart.en.md).

~~~sh
confpapers search --title "Back to the Future: Toward a Hybrid Architecture for Ad Hoc Teamwork"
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

The SDK and compiler are [MIT licensed](LICENSE). Source content retains its own terms. The bundled abstracts contain normalized published text from [ACL Anthology](https://aclanthology.org/faq/#copyright) and [PMLR](https://proceedings.mlr.press/pmlr-license-agreement.html) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Cite each paper using the stored title, authors, venue, year and URL. Retain the source and license notices when reusing excerpts. Other records contain bibliographic facts and source links only. Database terms remain separate. See [coverage and limits](docs/sources.md). Data rights do not extend to linked PDFs, models or translated works.

The static reader and optional self-hosted translation service are developed separately. A model host may have its own cost and terms. The SDK neither installs nor calls either product. Report corrections with the public ID, snapshot and source through the [project issue tracker](https://github.com/Violet2726/ai-conference-papers/issues).
