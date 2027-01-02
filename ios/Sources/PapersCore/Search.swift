import Foundation

public enum Facet: String, CaseIterable, Sendable {
    case venues, years, tracks, topics, presentations
}

public struct SearchPage: Sendable {
    public static let firstBatch = 12
    public static let nextBatch = 18
    public let query: Query
    public let items: [Paper]
    public let evidence: [String: SearchEvidence]
    public let total, scope, abstracts: Int
    public let terms, unmatched: [String]
    public let expansions: [String: String]
    public let outsideScope: Bool
}

struct Ranked: Decodable {
    struct Scope: Decodable { let records, abstracts: Int }
    let query: Query
    let order: [Int]
    let total: Int
    let scope: Scope
    let terms, unmatched, warnings: [String]
    let expansions: [String: String]
    let facets: [String: [String: Int]]
    let exact, rankable, requiresAbstract: Bool
}

extension Catalog {
    public func releaseCaches() {
        pendingEviction = readers != 0
        if !pendingEviction { resetEngine() }
    }

    public func search(_ query: Query, offset: Int = 0, limit: Int = 30,
                       explaining: Bool = false, input: Query.Input? = nil) async throws -> SearchPage {
        try await beginRead()
        defer { endRead() }
        guard offset >= 0, (1...200).contains(limit) else { throw CatalogError.invalid("无效分页。") }
        let start = ContinuousClock.now
        let result: Ranked = try await request(.init(op: "rank", query: query, input: input?.rawValue,
                                                    offset: offset, limit: limit))
        LocalTiming.report("Rank", since: start)
        let ranked = ContinuousClock.now
        let value = try await page(result, ordinals: result.order, total: result.total, explaining: explaining)
        LocalTiming.report("Search page", since: ranked)
        return value
    }

    func page(_ result: Ranked, ordinals: [Int], total: Int, explaining: Bool) async throws -> SearchPage {
        let show = explaining && (result.exact || result.rankable)
        let values = try await rows(ordinals, detail: show && result.requiresAbstract,
                                    explaining: show ? result.query : nil)
        var evidence = [String: SearchEvidence]()
        if show {
            for value in values {
                evidence[value.paper.id] = SearchEvidence(matches: value.matches, paper: value.paper)
            }
        }
        return SearchPage(query: result.query, items: values.map(\.paper.libraryCard), evidence: evidence,
                          total: total, scope: result.scope.records,
                          abstracts: result.scope.abstracts, terms: result.terms,
                          unmatched: result.unmatched, expansions: result.expansions,
                          outsideScope: result.warnings.contains("OUTSIDE_SCOPE"))
    }

    public func counts(for facet: Facet, in query: Query) async throws -> [String: Int] {
        try await beginRead()
        defer { endRead() }
        let result: Ranked = try await request(.init(op: "rank", query: query, limit: 0))
        guard let values = result.facets[facet.rawValue] else { throw CatalogError.integrity }
        return values
    }
}
