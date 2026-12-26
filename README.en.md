# AI Conference Papers

[Search papers](https://ai-conference-papers-web.vercel.app/) · [Catalog](confpapers/data/manifest.json) · [Web source](https://github.com/Violet2726/ai-conference-papers/tree/frontend) · [Optional translation service](https://github.com/Violet2726/ai-conference-papers/tree/services)

[中文](README.md) · [Agent guide](confpapers/AGENT.md) · [Contract](docs/schema.md) · [Rebuild the catalog](docs/maintenance.md)

The default `sdk` branch provides the Python library, CLI and offline catalog for agents. Find conference papers offline, verify the source, and hand the same ordered candidates to a researcher. The Python library and CLI use only the standard library at runtime. No account, remote search process, model, payment or telemetry is required.

## Start with a verified collection

Use Python 3.12 or later. **Git contains the complete catalog and index.** Clone the `sdk` branch once. You can disconnect after cloning.

~~~sh
git clone --depth 1 --branch sdk https://github.com/Violet2726/ai-conference-papers.git
cd ai-conference-papers
python -m confpapers status
python -m confpapers search '"retrieval augmented generation"' --edition acl/2023 --limit 5
python -m confpapers get acl-2023-short.133 --fields title,authors,abstract,url,evidence
~~~

Run `git pull --ff-only` in this checkout to update the code and data together. Verify the snapshot before resuming a research session. The examples below use `confpapers` as shorthand for `python -m confpapers`. For the standalone command, run `python -m pip install -e .` in a virtual environment.

The example restricts the search to 1,075 ACL 2023 long and short papers. The phrase matches 2 papers. Without quotes, the three terms can be in different fields and there are 5 hits. Omit `--edition` to search every conference.

For a research question, use `--explore` to rank partial matches in titles, abstracts and topics. For multiword questions, related forms that often occur together in papers can improve a match’s rank. Structured filters still apply. Leave the flag off for a strict search with phrases, exclusions or Boolean operators.

~~~sh
confpapers search --explore "How can retrieval help question answering?" --venue ACL --fields title,match
confpapers search 'ScanNet++' --venue ICCV
confpapers search --author 'Bernhard Scholkopf' --fields title,authors,match
~~~

Data lives in `confpapers/data/` and its manifest pin in `confpapers/pin.json`. Queries verify the blocks they read. To validate the whole catalog and locate a paper from a different venue, run the following commands.

~~~sh
confpapers verify
confpapers search '"high dimensional spheres"' --edition iclr/2023
~~~

The catalog spans **97,150 records from 42 editions of 11 conferences** in 2023–2026. Of these, **97,033 include an abstract**. Search the rest by title, author or identifier. Use `--with-abstract` for candidates with text. Check `status --detail` for coverage and publication status. PDF text is outside the search scope.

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

The [MIT license](LICENSE) covers the code. Follow `evidence.abstract.locator` to the text source. A separate `evidence.preprint` link identifies a related revision. Check the publication before citing a claim. See [coverage and limits](docs/sources.md) and [attribution](docs/data-disclaimer.md).

The static reader and optional self-hosted translation service are developed separately. A model host may have its own cost and terms. The SDK neither installs nor calls either product. Report corrections with the public ID, snapshot and source through the [project issue tracker](https://github.com/Violet2726/ai-conference-papers/issues).
