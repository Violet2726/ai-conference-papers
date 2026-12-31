import Foundation

/// The public SDK contract. A review contains criteria and an optional ordered
/// selection. Importing it never adds records to the user's library.
public struct Review: Sendable {
    public static let byteLimit = 2 * 1024 * 1024
    public let snapshot: String
    public let query: Query
    public let ids: [String]?
    public let created: Date
    public let reason: String?

    public enum Problem: LocalizedError, Equatable {
        case file, selection, snapshot, link, size
        public var errorDescription: String? {
            switch self {
            case .file: "请选择网页版或 SDK 导出的复核 JSON 文件。"
            case .selection: "请选择 1 到 5,000 篇不重复的检索结果。"
            case .snapshot: "目录指纹不同，不能将本机结果当作原检索结果。"
            case .link: "请粘贴 AI Conference Papers 的完整检索链接。"
            case .size: "复核文件不能超过 2 MB。"
            }
        }
    }

    init(snapshot: String, query: Query, ids: [String]? = nil, created: Date = .now, reason: String? = nil) {
        self.snapshot = snapshot
        self.query = query
        self.ids = ids
        self.created = created
        self.reason = reason
    }

    public static func read(_ data: Data) throws -> Self {
        guard data.count <= byteLimit else { throw Problem.size }
        do {
            let keys: Set<String> = ["kind", "contract", "created_at", "snapshot", "selection", "query", "ids", "reason"]
            let criteria: Set<String> = ["q", "author", "sort", "editions", "venues", "years", "tracks", "topics",
                                         "presentations", "expand", "explore", "include_inactive", "with_abstract"]
            guard let raw = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                  Set(raw.keys).isSubset(of: keys), !raw.values.contains(where: { $0 is NSNull }),
                  raw["kind"] as? String == "review", raw["contract"] as? Int == 5,
                  let snapshot = raw["snapshot"] as? String, snapshot.isDigest,
                  let stamp = raw["created_at"] as? String,
                  stamp.matches(#"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})\z"#),
                  let created = (try? Date(stamp, strategy: .iso8601.time(includingFractionalSeconds: true))) ??
                    (try? Date(stamp, strategy: .iso8601)),
                  let fields = raw["query"] as? [String: Any], Set(fields.keys).isSubset(of: criteria),
                  !fields.values.contains(where: { $0 is NSNull }),
                  let selection = raw["selection"] as? String else { throw Problem.file }
            let query = try JSONDecoder().decode(Query.self, from: JSONSerialization.data(withJSONObject: fields)).normalized()
            let ids = raw["ids"] as? [String]
            if selection == "selected" {
                guard let ids, (1...5000).contains(ids.count), ids.allSatisfy(isPaperID) else { throw Problem.file }
            } else if selection != "all" || raw["ids"] != nil { throw Problem.file }
            let reason = raw["reason"] as? String
            if raw["reason"] != nil {
                guard let reason, reason.unicodeScalars.count <= 512 else { throw Problem.file }
            }
            return Review(snapshot: snapshot, query: query, ids: ids, created: created, reason: reason)
        } catch { throw Problem.file }
    }

    /// Re-export only verified public selections. Never forward a prior author's
    /// reason or arbitrary fields from an imported file.
    func data() throws -> Data {
        var fields: [String: Any] = ["q": query.q, "editions": query.editions,
                                     "sort": query.sort.rawValue, "expand": query.expand]
        if !query.author.isEmpty { fields["author"] = query.author }
        if !query.years.isEmpty { fields["years"] = query.years }
        for (name, values) in [("venues", query.venues), ("tracks", query.tracks), ("topics", query.topics),
                               ("presentations", query.presentations)] where !values.isEmpty { fields[name] = values }
        if query.explore { fields["explore"] = true }
        if query.with_abstract { fields["with_abstract"] = true }
        if query.include_inactive { fields["include_inactive"] = true }
        var object: [String: Any] = ["kind": "review", "contract": 5, "snapshot": snapshot, "query": fields,
                                     "selection": ids == nil ? "all" : "selected",
                                     "created_at": created.formatted(.iso8601)]
        if let ids { object["ids"] = ids }
        let data = try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys, .withoutEscapingSlashes])
        guard data.count <= Self.byteLimit else { throw Problem.size }
        return data
    }
}

public struct ReviewReport: Sendable {
    public let document: Review
    public let total: Int
    public private(set) var matched = [String]()
    public private(set) var duplicate = [String]()
    public private(set) var outside = [String]()
    public private(set) var missing = [String]()
    private(set) var ordinals = [Int]()

    init(_ document: Review, result: Ranked, routes: [[Int]]) throws {
        self.document = document
        total = result.total
        guard let ids = document.ids else { return }
        guard ids.count == routes.count else { throw CatalogError.integrity }
        let allowed = Set(result.order)
        var seen = Set<String>()
        for (id, route) in zip(ids, routes) {
            try Task.checkCancellation()
            guard seen.insert(id).inserted else { duplicate.append(id); continue }
            guard let ordinal = route.first else { missing.append(id); continue }
            guard allowed.contains(ordinal) else { outside.append(id); continue }
            matched.append(id)
            ordinals.append(ordinal)
        }
    }
}

extension Catalog {
    public func review(_ document: Review) async throws -> ReviewReport {
        try await beginRead()
        defer { endRead() }
        guard document.snapshot == info.snapshot else { throw Review.Problem.snapshot }
        let result: Ranked = try await request(.init(op: "rank", query: document.query, limit: document.ids == nil ? 0 : nil))
        var routes = [[Int]]()
        if let ids = document.ids {
            routes = try await request(.init(op: "lookup", keys: ids.map { "id:" + $0 }))
        }
        return try ReviewReport(document, result: result, routes: routes)
    }

    public func exportReview(_ query: Query, ids: [String]? = nil) async throws -> Data {
        if let ids {
            guard (1...5000).contains(ids.count), ids.allSatisfy(isPaperID) else { throw Review.Problem.selection }
        }
        let document = Review(snapshot: info.snapshot, query: try query.normalized(), ids: ids)
        let report = try await review(document)
        if let ids, ids != report.matched { throw Review.Problem.selection }
        return try document.data()
    }

    public func selection(in report: ReviewReport, offset: Int = 0, limit: Int = 30) async throws -> SearchPage {
        try await beginRead()
        defer { endRead() }
        guard report.document.snapshot == info.snapshot else { throw Review.Problem.snapshot }
        guard report.document.ids != nil else { throw Review.Problem.selection }
        guard offset >= 0, (1...200).contains(limit) else { throw CatalogError.invalid("无效分页。") }
        let result: Ranked = try await request(.init(op: "rank", query: report.document.query, limit: 0))
        return try await page(result, ordinals: Array(report.ordinals.dropFirst(offset).prefix(limit)),
                              total: report.ordinals.count, explaining: true)
    }
}
