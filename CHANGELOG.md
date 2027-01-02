# Changelog

## Unreleased

- When several methods or conditions share a reported metric and their scores cannot be matched separately, the PDF reader and saved summaries now point to the page or field to check. Structural coverage stays independent of this finding.
- Web and iPhone preserve an undo when a sync reply is lost and another device has already edited the record. Core 2.15.0 tracks affected tags, saved and read status, cleared history and pinned searches locally. Independent remote changes still merge.
- Web and iPhone now check the owner and purpose of private PDF transfers in core 2.14.0. Opening a previously verified file still requires a matching grant.
- On iPhone, clearing reading history also removes the local zoom and page of each affected PDF. Upgrades move the old file index into the protected library without copying PDF bytes.

- Keep cleared PDF history private when a second device resumes reading offline. Core 2.13.1 syncs only the locations that changed on that device.
- Explore a sparse search from Web or iPhone, or request `Query.topic_alternative()` in Python. Core 2.13.0 offers partial matching for plain questions while preserving filters and leaving the original search intact.
- Protect pending edits when a sync response only covers part of a batch. Core 2.12.1 checks that a change in the download feed matches the submitted record and content before iPhone or Web can clear the edit.
- Find a name in long author lists on iPhone and the Web. Core 2.12.0 matches a single fragment or several name prefixes in any order, ignores common Latin accents and keeps duplicate credits in their printed positions.
- Find authors whose names repeat a word, such as Li Li. Core 2.11.2 requires distinct matches within one name, even when a search allows accent variants.
- Read formulas in saved notes on iPhone and the Web. Copy a typeset expression with its original delimiters or edit the exact source, including any PDF excerpt links.
- Reopen papers from verified results and reading lists without fetching their identifier blocks again. Core 2.11.1 shares this shortcut across the SDK, Web and iPhone within an open snapshot.
- Read and share PDF excerpts without long navigation codes. The iPhone and Web clients use core 2.11.0 to keep page numbers, edition details and quoted material visible. Editing and backups retain the original links.
- Keep later edits on iPhone and Web when a sync reply is lost, including edits that undo a note. If another device also changed the note, core 2.10.1 keeps both versions for review. Web editors also check the saved text when version numbers match.
- Reopen saved PDF passages on iPhone and the Web. Core 2.10.0 checks the source, printed page and translation task before either reader tries to highlight a quotation. Repeated phrases use their printed position.
- Review concurrent edits on both clients with core 2.9.0. Appending a draft keeps newer tags and reading progress. A stale window cannot overwrite a newer note or restore a record twice.
- Verify selected papers in one core 2.8.0 operation across Python, Web and iOS. Public review links and files accept mixed-case venue names while preserving the exact case of publication identifiers. Large SDK selections no longer require one lookup per paper.
- Browse PDF matches in context before jumping on the Web. Both readers use core 2.7.0 to keep complete characters and join wrapped words in previews. Search results in partial translations show source page numbers.
- Find a passage across both broken words and hyphenated compounds in the iPhone and Web PDF readers. Core 2.6.0 returns the printed selection, including original ligatures and line breaks.
- Share source ranges for inline typography and equations in core 2.5.0. Styled phrases wrap in both readers. Copying a whole expression preserves its TeX, and a partial phrase yields the selected text. Long equations fit the printed column.
- Resolve OpenReview discussion links to the paper in shared core 2.4.0. The saved query drops comment and referrer parameters. Repeated or unknown parameters remain invalid.
- Read selected fields, match spans, facets and coverage warnings in CLI text output. Batch lookups retain the original input positions even on partial failure.

## 2027.1.2

- Updated the offline catalog to data-2027.01.02. The WWW proceedings and conference schedule credit Yang Chang as third author of *Causality Enhancement for Cross-Domain Recommendation*. Search and citations use the conference byline. The earlier preprint credits a different author, so its abstract is no longer attributed to this paper.

## 2027.1.1

- Updated the offline catalog to data-2027.01.01. Corrected two WWW 2026 titles using the ACM deposits, preserving the superscript in AC²L-GAD and removing stray question marks from Smaller but Better. The 97,150 paper IDs, bylines and abstract sources are unchanged.
- Rebuilt the indexes with the shared 2.3.0 core. Resolve AC2L-GAD and AC²L-GAD to the same paper. Start a new search before paging across snapshots.

## 2026.12.31

- Use one versioned search engine for the SDK, the browser worker and iPhone. Keep the data-2026.12.28.2 snapshot, evidence offsets, global relevance statistics and review format.
- Install the complete offline catalog and native extension together in a precompiled CPython wheel. Source builds use the pinned Rust toolchain and maturin.

## 2026.12.28.2

- Added the 51 named SIGIR 2026 sessions as research topics for 287 papers. The schedule is linked as the source of 623 abstracts. Published titles and author order still come from the proceedings.
- Removed TeX abstract delimiters from three records without changing the underlying prose.

## 2026.12.28.1

- Resolve article and PDF URLs against the offline index without a second list of publishers. A valid but absent link returns NOT_FOUND. Malformed identifiers remain invalid.
- Restored seven titles from published evidence across WWW and KDD. Two verified articles now link to the published PDF and carry the printed byline and abstract. A third missing abstract is attributed to the matching preprint version.

## 2026.12.28

- Corrected 20 bylines against published first pages, including 12 missing author positions. Rechecked preprint matches without changing the set of papers or abstracts.
- Aligned publisher links, query whitespace, evidence offsets and invalid scope errors with the reader. Paths with dot segments and malformed percent escapes are rejected before lookup.

## 2026.12.27

- Preserve mathematical notation in ACL titles and abstracts. Five ACL abstracts have corrections checked against their published first pages. The snapshot still contains 97,150 records and 97,033 abstracts.
- Reuse lexical matches across repeated searches and filter changes within one catalog session.

## 2026.12.26

- Catalog contract 5 records the origin of each abstract and any separate preprint. Search and local snapshot installation work offline. Update the checked-out code and data with Git.
- The offline catalog contains 97,150 records and 97,033 abstracts. One verified set of detail blocks supplies the records. The Git checkout and the matching web build share the [snapshot](paperdata/pin.json).
- Full titles are checked against the catalog, including titles with punctuation. Topic exploration rewards complete coverage and consecutive phrases. Related forms supported by the corpus can strengthen a multiword match without admitting extra papers. Optional acronym expansion shows the attested long form. Technical suffixes and byline spellings are searchable. Search by a credited arXiv reference or filter candidates with `--with-abstract`. Conference acronyms and slugs serialize to the same filter.
- Reviewed publication and metadata sources, corrected bylines, documented unresolved DOIs and excluded conflicting or recalled preprints. See [the evidence rules](docs/sources.md).
- The earlier 2026.12.23 snapshot is withdrawn. Update the installed SDK, verify the pin and explicitly run `confpapers sync` if a separate installation still points to that snapshot. Rerun searches before sharing a review.
