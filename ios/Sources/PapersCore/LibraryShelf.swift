import Foundation

/// Keep filtering, locale-aware comparisons and sorting outside both the main
/// actor and the SQLite writer. A snapshot remains valid during a sync.
public enum LibraryShelf: CaseIterable, Sendable, Hashable {
    case saved, recent, notes, read

    @concurrent
    public func select(_ state: LibrarySnapshot, tag: LibraryText? = nil, text: String = "") async throws
        -> (entries: [LibraryEntry], tags: [LibraryText]) {
        let start = ContinuousClock.now
        defer { LocalTiming.report("Library filter", since: start) }
        let term = text.trimmingCharacters(in: .whitespacesAndNewlines)
        var matches = [(rank: Int, id: String)]()
        var labels = Set<LibraryText>()
        for (index, entry) in state.entries.values.enumerated() {
            if index.isMultiple(of: 64) { try Task.checkCancellation() }
            if let tags = entry.tags { labels.formUnion(tags) }
            if let tag, entry.tags?.contains(tag) != true { continue }
            let rank: Int
            switch self {
            case .saved where entry.saved > 0: rank = entry.saved
            case .recent where entry.opened > 0: rank = entry.opened
            case .notes where !entry.note.isEmpty: rank = entry.modified
            case .read where entry.read: rank = entry.modified
            default: continue
            }
            if !term.isEmpty {
                let paper = entry.card
                func contains(_ field: String) -> Bool { field.localizedStandardContains(term) }
                guard contains(paper.title) || contains(paper.id) || contains(paper.venue) ||
                    paper.authors.contains(where: contains) || entry.tags?.contains(where: { contains($0.text) }) == true ||
                    contains(entry.note) else { continue }
            }
            matches.append((rank, entry.id))
        }
        matches.sort { ($0.rank, $0.id) > ($1.rank, $1.id) }
        try Task.checkCancellation()
        return (matches.compactMap { state.entries[$0.id] }, labels.sorted())
    }
}
