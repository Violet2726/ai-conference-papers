import Foundation

struct CatalogRow: Decodable {
    let paper: Paper
    let matches: [SearchMatch]
}

extension Catalog {
    func records(_ ordinals: [Int], detail: Bool) async throws -> [Paper] {
        try await rows(ordinals, detail: detail, explaining: nil).map { detail ? $0.paper : $0.paper.libraryCard }
    }

    /// Prefer a complete page already on disk to downloading a title-only
    /// counterpart. The shared reader decompresses once and returns just the
    /// requested ordinals, even for sparse, non-contiguous result pages.
    func rows(_ ordinals: [Int], detail: Bool, explaining query: Query?) async throws -> [CatalogRow] {
        guard ordinals.allSatisfy({ (0..<info.records).contains($0) }) else { throw CatalogError.integrity }
        var rows = [CatalogRow]()
        for start in stride(from: 0, to: ordinals.count, by: 200) {
            let ids = Array(ordinals[start..<min(start + 200, ordinals.count)])
            if detail {
                rows += try await read(ids, full: true, query: query)
                continue
            }
            let pages = Set(ids.map { $0 / 32 }).sorted()
            let full: [CatalogBlock] = try await request(.init(op: "blocks", role: "details", pages: pages))
            guard full.count == pages.count else { throw CatalogError.integrity }
            let available = try Set(zip(pages, full).compactMap { try disk.has($1) ? $0 : nil })
            var indexed = [Int: CatalogRow]()
            for useDetails in [true, false] {
                let subset = ids.filter { available.contains($0 / 32) == useDetails }
                guard !subset.isEmpty else { continue }
                let values = try await read(subset, full: useDetails, query: query)
                for (i, paper) in zip(subset, values) { indexed[i] = paper }
            }
            for i in ids {
                guard let paper = indexed[i] else { throw CatalogError.integrity }
                rows.append(paper)
            }
        }
        return rows
    }

    private func read(_ ids: [Int], full: Bool, query: Query?) async throws -> [CatalogRow] {
        let role = full ? "details" : "cards"
        let values: [CatalogRow]
        if let query {
            values = try await request(.init(op: "hits", query: query, role: role, ordinals: ids))
        } else {
            let records: [Paper] = try await request(.init(op: "records", role: role, ordinals: ids))
            values = records.map { CatalogRow(paper: $0, matches: []) }
        }
        guard values.count == ids.count else { throw CatalogError.integrity }
        for row in values {
            let paper = row.paper
            guard isPaperID(paper.id), !paper.title.trimmed.isEmpty else { throw CatalogError.integrity }
            if full {
                guard let source = paper.evidence, let url = paper.url, url == source.locator,
                      info.editions.contains(where: { $0.key == source.source && $0.year == paper.year && $0.venue == paper.venue }),
                      (paper.abstract == nil) == (source.abstract == nil) else { throw CatalogError.integrity }
            }
        }
        return values
    }
}
