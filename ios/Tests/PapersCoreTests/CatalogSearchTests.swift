import Foundation
import Testing
@testable import PapersCore

@MainActor
private func resolved(_ search: CatalogSearch) async throws -> Query {
    await search.load?.value
    #expect(search.failure == nil)
    return try #require(search.page?.query)
}

@Test func partialMatchingPreservesOfflineScopeAndNeverDropsOperators() throws {
    var query = Query("long document summarization factual consistency")
    query.editions = ["acl-2023"]
    query.years = [2023]
    query.sort = .year
    let alternative = try #require(query.topicAlternative)
    #expect(!query.explore)
    query.explore = true
    #expect(alternative == query)
    #expect(alternative.topicAlternative == nil)
    #expect(Query("title:\"document summarization\"").topicAlternative == nil)
}

@Test @MainActor func rapidInputAndResumingAfterInterruptionKeepOnlyTheCurrentResult() async throws {
    let catalog = try testCatalog()
    let search = CatalogSearch()
    let id = "acl-2023-short.44"
    var remembered = [Query]()
    for i in 1...id.count {
        search.replace(Query(String(id.prefix(i))), input: .text, in: catalog)
        search.submit { remembered.append($0) }
    }
    search.pause()
    search.resume(in: catalog)
    search.submit { remembered.append($0) }
    let result = try await resolved(search)
    #expect(search.rows.map(\.id) == [id])
    #expect(remembered == [result])
    search.replace(Query("acl-2023-short.133"), input: .text, in: catalog)
    #expect(search.page == nil && search.rows.isEmpty && search.evidence.isEmpty)
    search.replace(Query(), in: catalog)
    #expect(search.page == nil && search.failure == nil)
    search.replace(Query(id), input: .text, in: catalog)
    _ = try await resolved(search)
    #expect(search.rows.map(\.id) == [id])
    #expect(remembered == [result])
}

@Test @MainActor func literalSearchAndPaginationAreNewEditsEvenWhenTextMatches() async throws {
    let catalog = try testCatalog()
    let search = CatalogSearch()
    let label = Query("K2VAE")
    search.replace(label, input: .text, in: catalog)
    let printed = try await resolved(search)
    #expect(printed.q.hasPrefix("title:\""))
    #expect(search.rows.contains { $0.id == "icml-2025-71Mm8GDGYd" })
    search.replace(label, in: catalog)
    #expect(search.page == nil)
    _ = try await resolved(search)
    #expect(search.rows.isEmpty)
    search.replace(Query("retrieval"), in: catalog)
    _ = try await resolved(search)
    #expect(search.rows.count == SearchPage.firstBatch)
    await search.nextPage(in: catalog)
    #expect(search.rows.count == SearchPage.firstBatch + SearchPage.nextBatch)
    #expect(Set(search.rows.map(\.id)).count == search.rows.count)
    search.pause()
    search.resume(in: catalog)
    #expect(search.rows.count == SearchPage.firstBatch + SearchPage.nextBatch)
}
