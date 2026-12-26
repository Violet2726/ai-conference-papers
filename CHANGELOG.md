# Changelog

## 2026.12.26

- Catalog contract 3 records the origin of each abstract and any separate preprint. Search and local snapshot installation work offline. Update the checked-out code and data with Git.
- The offline catalog contains 97,150 records and 97,033 abstracts. One verified set of detail blocks supplies the records. The Git checkout and the matching web build share the [snapshot](confpapers/pin.json).
- Complete titles rank first for relevance. Topic exploration uses partial matches, field-aware ranking and adjacent phrases. Technical suffixes and byline spellings are searchable. Search by a credited arXiv reference or filter candidates with `--with-abstract`. Conference acronyms and slugs serialize to the same filter.
- Reviewed publication and metadata sources, corrected bylines, documented unresolved DOIs and excluded conflicting or recalled preprints. See [the evidence rules](docs/sources.md).
- The earlier 2026.12.23 snapshot is withdrawn. Update the `sdk` checkout, verify the pin and explicitly run `confpapers sync` if a separate installation still points to that snapshot. Rerun searches before sharing a review.
