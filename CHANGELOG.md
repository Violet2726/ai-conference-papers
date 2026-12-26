# Changelog

## 2026.12.26

- The offline catalog contains 97,150 records and 83,028 abstracts. One verified set of detail blocks supplies the records. The wheel, portable catalog and matching web build share the [snapshot](confpapers/pin.json).
- Complete multiword titles rank first for relevance. Search by a credited arXiv reference or filter candidates with `--with-abstract`. Conference acronyms and slugs serialize to the same filter.
- Reviewed publication and metadata sources, corrected bylines, documented unresolved DOIs and excluded conflicting or recalled preprints. See [the evidence rules](docs/sources.md).
- The earlier 2026.12.23 snapshot is withdrawn. Install this wheel, verify the pin and explicitly run `confpapers sync` if a separate installation still points to that snapshot. Rerun searches before sharing a review.
