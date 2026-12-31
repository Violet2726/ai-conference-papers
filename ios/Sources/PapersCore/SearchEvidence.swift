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
    public struct Snippet: Equatable, Sendable {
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
