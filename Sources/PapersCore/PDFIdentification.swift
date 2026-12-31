import Foundation

extension Catalog {
    /// Keep association independent of filenames. Use the SDK's title postings
    /// to find candidates, then check the entire printed title before suggesting.
    /// A suggestion is not an assertion of file provenance.
    public func suggestedPapers(metadata: String?, lines: [ReadingSection.Line]) throws -> [Paper] {
        func compact(_ text: String) -> String {
            text.precomposedStringWithCompatibilityMapping.lowercased().filter {
                $0.isLetter || $0.isNumber || "+=<>≤≥".contains($0)
            }
        }

        let eligible = lines.prefix(180).filter {
            $0.y < 0.44 && $0.text.count >= 6 && $0.text.count <= 300 && $0.size.isFinite &&
                $0.width > 0.08 && $0.text.contains(where: \.isLetter)
        }
        var titles = [String]()
        if let big = eligible.map(\.size).max(), big > 0 {
            let prominent = eligible.filter { $0.size >= big * 0.92 }.sorted { $0.y < $1.y }
            if let top = prominent.first {
                let title = prominent.prefix(4).prefix { $0.y - top.y < 0.1 }.map(\.text).joined(separator: " ")
                titles.append(title)
            }
        }
        if let metadata, metadata.count <= 512 { titles.append(metadata) }
        var attempts = Set<String>()
        var seen = Set<String>()
        var matches = [Paper]()
        for raw in titles {
            try Task.checkCancellation()
            let title = compact(raw)
            guard title.count >= 8, title.count <= 512, attempts.insert(title).inserted else { continue }
            let words = raw.precomposedStringWithCompatibilityMapping.lowercased()
                .split { !$0.isLetter && !$0.isNumber }
                .filter { (2...48).contains($0.count) }
                .sorted { $0.count > $1.count }
            guard !words.isEmpty else { continue }
            var query = Query(words.prefix(7).map { "title:" + $0 }.joined(separator: " "))
            // PDF extraction may join adjacent words. The exact-title check
            // below applies even in exploration mode.
            query.explore = true
            query.include_inactive = true
            do {
                let batch = try search(query, limit: 24)
                for paper in batch.items where compact(paper.title) == title && seen.insert(paper.id).inserted {
                    matches.append(paper)
                }
            } catch CatalogError.invalid { continue }
        }
        return matches
    }
}
