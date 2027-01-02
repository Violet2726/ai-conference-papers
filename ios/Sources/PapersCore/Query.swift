import Foundation

public struct Query: Codable, Hashable, Sendable {
    /// Apply input assistance only at the point of entry. Links, saved
    /// searches, reviews, pagination and exports replay the resolved query.
    public enum Input: String, Hashable, Sendable { case text, paste }

    public enum Sort: String, Codable, CaseIterable, Sendable {
        case relevance, year, oldest, title
    }
    public var q = "", author = ""
    public var editions = [String](), venues = [String](), years = [Int]()
    public var topics = [String](), tracks = [String](), presentations = [String]()
    public var sort = Sort.relevance
    public var expand = false, explore = false, include_inactive = false, with_abstract = false

    public init(_ q: String = "") { self.q = q }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        func get<T: Decodable>(_ key: CodingKeys, _ value: T) throws -> T {
            try c.decodeIfPresent(T.self, forKey: key) ?? value
        }
        q = try get(.q, "")
        author = try get(.author, "")
        editions = try get(.editions, [])
        venues = try get(.venues, [])
        years = try get(.years, [])
        topics = try get(.topics, [])
        tracks = try get(.tracks, [])
        presentations = try get(.presentations, [])
        sort = try get(.sort, .relevance)
        expand = try get(.expand, false)
        explore = try get(.explore, false)
        include_inactive = try get(.include_inactive, false)
        with_abstract = try get(.with_abstract, false)
    }

    /// A blank edition list means the entire catalog. Never serialize an
    /// empty intersection as a blank list, or discard other active filters.
    public func restricted(to downloaded: Set<String>) -> Self? {
        let subset = editions.isEmpty ? downloaded : downloaded.intersection(editions)
        guard !subset.isEmpty else { return nil }
        var copy = self
        copy.editions = subset.sorted()
        return copy
    }

    /// Offer a separate search without changing the current results or filters.
    public var topicAlternative: Query? {
        guard let allowed: Bool = try? CatalogEngine().call(.init(op: "can_explore", query: self)),
              allowed else { return nil }
        var copy = self
        copy.explore = true
        return copy
    }

    func normalized() throws -> Query {
        try CatalogEngine().call(.init(op: "query", query: self))
    }
}

extension String {
    var trimmed: String {
        replacingOccurrences(of: "\u{FEFF}", with: " ").replacingOccurrences(of: "\u{85}", with: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }

    func matches(_ pattern: String) -> Bool {
        range(of: pattern, options: .regularExpression) != nil
    }
}
