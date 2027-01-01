import Foundation

/// Links use the website's hash route. They are decoded entirely on-device.
/// Web page numbers depend on a browser preference, so only the search and
/// the optional highlighted paper are transferred.
public struct SearchLink: Sendable {
    public static let host = "ai-conference-papers-web.vercel.app"
    private static let prefix = "https://" + host + "/#/search?"
    private static let relative = "/#/search?"
    public let snapshot: String?
    public let query: Query
    public let paper: String?

    public static func recognizes(_ text: String) -> Bool {
        text.hasPrefix(prefix) || text.hasPrefix(relative)
    }

    public init(_ text: String) throws {
        let link = text.trimmed
        guard link.utf8.count <= 4096, Self.recognizes(link) else { throw Review.Problem.link }
        let rest = link.dropFirst(link.hasPrefix(Self.prefix) ? Self.prefix.count : Self.relative.count)
        func decode(_ item: Substring) throws -> String {
            let encoded = item.replacingOccurrences(of: "+", with: " ")
            guard let value = encoded.removingPercentEncoding else { throw Review.Problem.link }
            return value
        }
        var values = [String: [String]]()
        let repeated: Set<String> = ["edition", "venue", "year", "track", "topic", "presentation"]
        let single: Set<String> = ["s", "paper", "page", "q", "author", "sort", "expand", "include_inactive", "explore", "with_abstract"]
        for pair in rest.split(separator: "&") {
            let parts = pair.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
            guard parts.count == 2 else { throw Review.Problem.link }
            let key = try decode(parts[0])
            guard repeated.contains(key) || (single.contains(key) && values[key] == nil) else { throw Review.Problem.link }
            values[key, default: []].append(try decode(parts[1]))
        }
        func flag(_ name: String) throws -> Bool {
            switch values[name]?.first {
            case "1": true
            case "0", nil: false
            default: throw Review.Problem.link
            }
        }
        let snapshot = values["s"]?.first
        let paper: String?
        do { paper = try values["paper"].flatMap { try Review.references($0).first } }
        catch { throw Review.Problem.link }
        guard snapshot?.isDigest ?? true,
              let page = Int(values["page"]?.first ?? "1"), (1...1_000_000).contains(page),
              let sort = Query.Sort(rawValue: values["sort"]?.first ?? "relevance") else { throw Review.Problem.link }
        var query = Query(values["q"]?.first ?? "")
        query.author = values["author"]?.first ?? ""
        query.editions = values["edition"] ?? []
        query.venues = values["venue"] ?? []
        query.tracks = values["track"] ?? []
        query.topics = values["topic"] ?? []
        query.presentations = values["presentation"] ?? []
        query.years = try (values["year"] ?? []).map {
            guard $0.utf8.count == 4, let year = Int($0) else { throw Review.Problem.link }
            return year
        }
        query.sort = sort
        query.expand = try flag("expand")
        query.explore = try flag("explore")
        query.include_inactive = try flag("include_inactive")
        query.with_abstract = try flag("with_abstract")
        self.query = try query.normalized()
        self.snapshot = snapshot
        self.paper = paper
    }

    public func document(on current: String) -> Review {
        Review(snapshot: snapshot ?? current, query: query, ids: paper.map { [$0] })
    }

    public static func url(for criteria: Query, snapshot: String, paper: String? = nil) throws -> URL {
        let q = try criteria.normalized()
        guard snapshot.isDigest else { throw Review.Problem.link }
        let allowed = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~")
        var pairs = ["s=" + snapshot]
        func add(_ key: String, _ value: String) {
            guard !value.isEmpty, let encoded = value.addingPercentEncoding(withAllowedCharacters: allowed) else { return }
            pairs.append(key + "=" + encoded.replacingOccurrences(of: "%20", with: "+"))
        }
        add("q", q.q)
        for (name, values) in [("edition", q.editions), ("venue", q.venues), ("year", q.years.map(String.init)),
                               ("track", q.tracks), ("topic", q.topics), ("presentation", q.presentations)] {
            for value in values { add(name, value) }
        }
        add("author", q.author)
        if q.sort != .relevance { add("sort", q.sort.rawValue) }
        if q.expand { add("expand", "1") }
        if q.explore { add("explore", "1") }
        if q.include_inactive { add("include_inactive", "1") }
        if q.with_abstract { add("with_abstract", "1") }
        if let paper {
            guard let id = try? Review.references([paper]).first else { throw Review.Problem.link }
            add("paper", id)
        }
        let raw = prefix + pairs.joined(separator: "&")
        guard raw.utf8.count <= 4096, let url = URL(string: raw, encodingInvalidCharacters: false) else {
            throw Review.Problem.link
        }
        return url
    }
}
