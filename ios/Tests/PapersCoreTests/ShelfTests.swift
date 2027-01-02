import Foundation
import Testing
@testable import PapersCore

@Test func aTagFromAnotherClientKeepsItsExactIdentity() async throws {
    let catalog = try testCatalog()
    let pin = catalog.info.snapshot
    var a = LibraryEntry(card: try await catalog.paper(id: "acl-2023-short.133"), snapshot: pin)
    var b = LibraryEntry(card: try await catalog.paper(id: "aaai-2023-25070"), snapshot: pin)
    try a.setTag("\u{00C5}", included: true, at: 1)
    try a.setTag("A\u{030A}", included: true, at: 2)
    try b.setTag("\u{00C5}", included: true, at: 3)
    #expect(a.tags?.count == 2)
    try a.setTag("\u{00C5}", included: false, at: 4)
    var state = LibrarySnapshot()
    state.entries = [a.id: a, b.id: b]
    let all = try await LibraryShelf.saved.select(state)
    #expect(all.tags.count == 2)
    #expect(try await LibraryShelf.saved.select(state, tag: "A\u{030A}").entries == [a])
    #expect(try await LibraryShelf.saved.select(state, tag: "\u{00C5}").entries == [b])
}

@Test func independentLibraryScopesPreserveFiltersAndOrder() async throws {
    let catalog = try testCatalog()
    let pin = catalog.info.snapshot
    var li = LibraryEntry(card: try await catalog.paper(id: "acl-2023-short.133"), snapshot: pin)
    var adhoc = LibraryEntry(card: try await catalog.paper(id: "aaai-2023-25070"), snapshot: pin)
    li.saved = 12
    li.opened = 25
    li.note = "精读 §3.1  Late Retrieval"
    li.tags = ["方法", "QA"]
    li.modified = 35
    li.read = true
    adhoc.saved = 16
    adhoc.opened = 21
    adhoc.tags = ["方法", "Agents"]
    var state = LibrarySnapshot()
    state.entries = [li.id: li, adhoc.id: adhoc]
    let all = try await LibraryShelf.saved.select(state)
    #expect(all.entries.map(\.id) == [adhoc.id, li.id])
    #expect(Set(all.tags) == ["QA", "方法", "Agents"])
    #expect(try await LibraryShelf.recent.select(state).entries.map(\.id) == [li.id, adhoc.id])
    #expect(try await LibraryShelf.read.select(state, tag: "方法").entries == [li])
    #expect(try await LibraryShelf.notes.select(state, text: "精读").entries == [li])
    #expect(try await LibraryShelf.saved.select(state, tag: "方法", text: " Agents ").entries == [adhoc])
    #expect(try await LibraryShelf.saved.select(state, tag: "QA", text: "AAAi").entries.isEmpty)
    #expect(try await LibraryShelf.saved.select(state, text: "WEIZHE LIN").entries == [li])
    #expect(try await LibraryShelf.saved.select(state, text: "acl-2023-short.133").entries == [li])
}

@Test func onlyAChangeOfPaperContentsRequiresARebuiltShelf() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let owner = UUID().uuidString.lowercased()
    let catalog = try testCatalog()
    let pin = catalog.info.snapshot
    let store = try LibraryStore(directory: directory, owner: owner)
    let first = try await store.snapshot()
    let card = try await catalog.paper(id: "acl-2023-short.133")
    try await store.change(card: card, snapshot: pin) { $0.saved = 5 }
    let saved = try await store.snapshot()
    #expect(saved.entryRevision != first.entryRevision)
    let sent = try await store.batch()
    let id = try #require(sent.edits.first?.mutation)
    let receipt = SyncResult.Receipt(mutation: id, revision: 1)
    try await store.apply(.init(cursor: 0, more: false, changes: [], conflicts: [], accepted: [receipt]),
                          sent: sent, owner: owner)
    #expect(try await store.snapshot().entryRevision == saved.entryRevision)
    let query = Query("contrastiv*")
    try await store.remember(query: query, id: fingerprint(query.identityBytes(snapshot: pin)), snapshot: pin, at: 7)
    #expect(try await store.snapshot().entryRevision == saved.entryRevision)
    try await store.remove(.paper(try #require(saved.entries[card.id])))
    let removed = try await store.snapshot()
    #expect(removed.entryRevision != saved.entryRevision)
    #expect(removed.entries.isEmpty)
    #expect(saved.entries.count == 1)
}
