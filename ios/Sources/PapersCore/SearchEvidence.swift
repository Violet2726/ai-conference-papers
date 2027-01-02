import Foundation

/// 'start' and 'end' are the SDK's Unicode scalar offsets into the original
/// field. They are neither NSString UTF-16 offsets nor Swift character counts.
public struct SearchMatch: Hashable, Sendable, Decodable {
    public let field, term: String
    public let expanded: Bool?
    public let start, end: Int?
    public let text: String?
    public let author_index: Int?
}

public struct SearchEvidence: Equatable, Sendable {
    /// Filter the printed credits, retaining the same indices as search evidence.
    public static func authorIndices(_ names: [String], matching text: String) throws -> [Int] {
        if text.isEmpty { return Array(names.indices) }
        return try CatalogEngine().call(.init(op: "filter_authors", text: text, names: names))
    }

    public enum Row: Equatable, Sendable {
        case field(SearchMatch)
        case author(index: Int, hits: [SearchMatch])
    }

    /// A multi-word byline query can prove several spans on one credit.
    /// Keep credits in printed order, even when two people have the same name.
    public static func rows(_ matches: [SearchMatch], authors: [String]) -> [Row] {
        var rows = [Row]()
        var credits = [Int: [SearchMatch]]()
        var insertion: Int?
        for match in matches where match.field != "identifier" {
            if match.field == "author", let index = match.author_index, authors.indices.contains(index) {
                if insertion == nil { insertion = rows.count }
                credits[index, default: []].append(match)
            } else {
                rows.append(.field(match))
            }
        }
        if let insertion {
            let ordered = credits.sorted { $0.key < $1.key }.map { Row.author(index: $0.key, hits: $0.value) }
            rows.insert(contentsOf: ordered, at: insertion)
        }
        return rows
    }

    public struct Snippet: Decodable, Equatable, Sendable {
        public let before, hit, after: String
    }
    public let matches: [SearchMatch]
    public let excerpt: Snippet?

    init(matches: [SearchMatch], paper: Paper) {
        self.matches = matches
        guard let abstract = paper.abstract,
              let match = matches.first(where: { $0.field == "abstract" }),
              let start = match.start, let end = match.end, let text = match.text,
              start >= 0, end >= start, end <= abstract.unicodeScalars.count else { excerpt = nil; return }
        let scalars = abstract.unicodeScalars
        let left = scalars.index(scalars.startIndex, offsetBy: start)
        let right = scalars.index(scalars.startIndex, offsetBy: end)
        let preceding = scalars[..<left].suffix(46)
        let following = scalars[right...].prefix(118)
        let prefix = preceding.startIndex == scalars.startIndex ? String(preceding) :
            "…" + String(preceding.drop(while: { !$0.properties.isWhitespace }).dropFirst())
        let suffix = String(following) + (following.endIndex == scalars.endIndex ? "" : "…")
        excerpt = Snippet(before: prefix, hit: text, after: suffix)
    }
}
