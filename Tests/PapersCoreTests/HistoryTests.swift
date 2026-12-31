import Foundation
import Testing
@testable import PapersCore

@Test func exactQueryIdentityAndOrder() throws {
    var query = Query("  检索/\"AI\"  ")
    query.venues = ["ICLR", "AA AI", "AAAI"]
    query.years = [2025, 2024, 2024]
    query.tracks = ["A", "Z", "B"]
    query.author = " John Smith "
    query.explore = true
    let expected = #"["pin",{"q":"检索/\"AI\"","editions":[],"venues":["aaai","iclr"],"years":[2024,2025],"tracks":["A","B","Z"],"topics":[],"presentations":[],"author":"John Smith","sort":"relevance","expand":false,"explore":true,"include_inactive":false,"with_abstract":false}]"#
    #expect(try String(decoding: query.identityBytes(snapshot: "pin"), as: UTF8.self) == expected)
    query.years = [2026, 2027, 1800]
    #expect(throws: LibraryError.invalid) { try query.libraryQuery() }
}

@Test func clearHistoryRetainsNotesAndPinnedSearches() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let catalog = try Catalog(url: bundled)
    let pin = catalog.info.snapshot
    let store = try LibraryStore(directory: directory)
    for i in 1...24 {
        let query = Query("AI \(i)")
        let id = fingerprint(try query.identityBytes(snapshot: pin))
        try await store.remember(query: query, id: id, snapshot: pin, at: i, pinned: i == 1)
    }
    let results = try await store.snapshot()
    #expect(results.queries.count == 21)
    let saved = try await catalog.paper(id: "acl-2023-short.133")
    let unsaved = try await catalog.paper(id: "aaai-2023-25070")
    try await store.change(card: saved, snapshot: pin) {
        $0.opened = 55
        $0.pdfPosition = PDFPosition(sha256: pin, page: 3, at: 6)
        $0.version = 1
        $0.note = "核对表格"
    }
    try await store.change(card: unsaved, snapshot: pin) { $0.opened = 56 }
    #expect(try await store.snapshot().entries.count == 2)
    try await store.clearHistory()
    let restored = try await LibraryStore(directory: directory).snapshot()
    #expect(restored.queries.count == 1)
    #expect(restored.queries.first?.pinned == true)
    #expect(restored.entries[unsaved.id] == nil)
    #expect(restored.entries[saved.id]?.opened == 0)
    #expect(restored.entries[saved.id]?.pdfPosition == nil)
    #expect(restored.entries[saved.id]?.note == "核对表格")
}

@Test func searchAndLibraryApplyTheSameFilterLimits() throws {
    var query = Query(" retrieval ")
    query.topics = Array(repeating: "Computer Vision", count: 129)
    #expect(throws: CatalogError.self) { try query.normalized() }
    #expect(throws: LibraryError.invalid) { try query.libraryQuery() }
    query.topics.removeLast()
    #expect(try query.normalized().topics == ["Computer Vision"])
    query.editions = ["Acl/2023", "acl/2023", "ACL/2023"]
    #expect(try query.normalized().editions == ["acl/2023"])
    query.venues = [" "]
    #expect(throws: CatalogError.self) { try query.normalized() }
    query.venues = ["ACL"]
    query.tracks = ["Main\t"]
    #expect(throws: CatalogError.self) { try query.normalized() }
    query.tracks = [String(repeating: "a", count: 513)]
    #expect(throws: CatalogError.self) { try query.normalized() }
}
