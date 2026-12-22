# AI Conference Papers

[中文](README.md) · [Agent guide](confpapers/AGENT.md) · [Contract](docs/schema.md) · [Rebuild a release](docs/maintenance.md)

Find conference papers offline, verify the source, and hand the same ordered candidates to a researcher. The Python library and CLI use only the standard library at runtime. No account, remote search process, model, payment or telemetry is required.

## Start with a verified collection

Use Python 3.12 or later. From a distribution folder containing the supplied wheel, start in a new virtual environment.

~~~sh
python -m pip install --no-index ./confpapers-2026.12.1rc1-py3-none-any.whl
confpapers sync
confpapers status
confpapers search '"retrieval augmented generation"' --edition acl/2023 --limit 5
confpapers get acl-2023-short.133 --fields title,authors,abstract,url,evidence
~~~

No-argument sync installs **ACL 2023 only**, bundled with the wheel. The sample contains 1,075 long and short papers. The phrase above matches 2 papers. Without quotes, the three terms can be in different fields and the sample has 5 hits. From a source checkout use `python -m pip install .` or `python -m confpapers`.

To install the full local candidate, check the manifest fingerprint against an independently trusted pin. The example below is specific to the supplied release. This branch does not publish packages automatically.

~~~sh
confpapers sync --from full-v1.zip --snapshot 264c062961a211b7eef092e738c3115d212bb9a518b12e053b8dc13aa06d0803
confpapers verify
confpapers search '"high dimensional spheres"' --edition iclr/2023
~~~

The full candidate spans **97,155 records in 42 editions of 11 conferences**, 2023–2026. This is a bounded catalog. **20,328 abstracts** come from the official ACL and ICML volumes. Other abstracts are withheld pending rights evidence or missing from the source. The index contains no PDF text. Check `status --detail` for coverage and gaps, including schedule-only admissions.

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

The SDK and compiler are [MIT licensed](LICENSE). Source content retains its own terms. The bundled ACL sample contains metadata and normalized abstracts from [ACL Anthology](https://aclanthology.org/faq/#copyright) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The full local candidate also draws normalized published text from [PMLR](https://proceedings.mlr.press/pmlr-license-agreement.html). Cite each paper using the stored title, authors, venue, year and URL. Retain the source and license notices when reusing excerpts. The candidate is for local review and has no blanket redistribution clearance. Data rights do not extend to linked PDFs, models or translated works.

The static reader and optional self-hosted translation service are developed separately. A model host may have its own cost and terms. The SDK neither installs nor calls either product. Report corrections with the public ID, snapshot and source through the [project issue tracker](https://github.com/Violet2726/ai-conference-papers/issues).
