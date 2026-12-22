# Changelog

## 2026.12.1rc6 · Local release candidate

- Stream exports to stdout in bounded batches without requiring a writable temporary directory. Report a closed pipe as an I/O error. Keep file exports and receipts on their existing no-overwrite path.
- Look up copied paper titles through `Query.for_title` and `--title` in search, export and link. The adapter uses the existing phrase syntax and leaves the snapshot and request schema unchanged.
- Reuse compact per-document scores across filters and narrow phrases from the rarest term. No changes to release data, ranking, projections or cursor keys.
- Measure projected records once. Search and batch lookup now select the largest prefix within the requested byte budget, even when a shorter non-final page needs more room for its cursor. The snapshot and data format are unchanged.
- A pinned, read-only catalog replaces implicit downloads and client-specific indexes.
- Pure Python SDK and structured CLI support bounded projection, exact resolution, cursor pagination, review links, review files and six export formats.
- Static positional blocks serve both Python and the web reader. A small locator subset supports self-hosted services.
- Acquisition is isolated from client installation. Publication sources, field permissions, edition gaps and missing metadata travel with the snapshot.
- The source tree and wheel contain all 97,155 records. First use is offline with no setup. Alternate snapshots require an explicit fingerprint.
- No public package, remote release, live-model claim or independent relevance score accompanies this entry.
