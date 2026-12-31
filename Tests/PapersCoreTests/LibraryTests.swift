import Foundation
import Testing
@testable import PapersCore

private let owner = UUID().uuidString.lowercased()
private func stores(_ directory: URL) async throws -> (Catalog, Paper, LibraryStore) {
    let catalog = try Catalog(url: bundled)
    let paper = try await catalog.paper(id: "acl-2023-short.133")
    let db = try LibraryStore(directory: directory, owner: owner)
    return (catalog, paper, db)
}

private func receipt(_ sent: SyncBatch, revision: Int, changes: [SyncResult.Remote] = []) -> SyncResult {
    SyncResult(cursor: changes.last?.revision ?? sent.cursor, more: false, changes: changes,
               conflicts: [], accepted: sent.edits.map { .init(mutation: $0.mutation, revision: revision) })
}

private func remote(_ entry: LibraryEntry, _ revision: Int) -> SyncResult.Remote {
    .init(table: "papers", key: entry.id, mutation: UUID().uuidString.lowercased(), value: .paper(entry), revision: revision)
}

@Test func queuedEditsSurviveRestartAndDelayedReceipts() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    try await db.change(card: paper, snapshot: catalog.info.snapshot) { $0.saved = 134 }
    #expect(try await db.verify().pending == 1)
    let sent = try await db.batch()
    let edit = try #require(sent.edits.first)
    let json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(edit)) as! [String: Any]
    let card = (json["value"] as! [String: Any])["card"] as! [String: Any]
    #expect(card["topic"] != nil && card["presentation"] != nil && card["track"] != nil)
    #expect(card["abstract"] == nil)
    let reboot = try LibraryStore(directory: directory, owner: owner)
    #expect(try await reboot.batch().edits.first?.mutation == edit.mutation)
    try await reboot.change(card: paper, snapshot: catalog.info.snapshot) { $0.note = "结构化表格"; $0.version = 1 }
    try await reboot.apply(receipt(sent, revision: 7), sent: sent, owner: owner)
    let next = try await reboot.batch()
    #expect(next.edits.first?.base == 7)
    #expect(next.edits.first?.mutation != edit.mutation)
    let data = try await reboot.snapshot()
    #expect(data.entries[paper.id]?.note == "结构化表格")
    #expect(data.pending == 1)
    try await reboot.apply(receipt(next, revision: 8), sent: next, owner: owner)
    #expect(try await reboot.batch().edits.isEmpty)
    let anonymous = try LibraryStore(directory: directory)
    #expect(try await anonymous.snapshot().entries.isEmpty)
    await #expect(throws: LibraryError.wrongAccount) { try await anonymous.batch() }
    await #expect(throws: LibraryError.wrongAccount) { try await db.apply(receipt(sent, revision: 1), sent: sent, owner: "other") }
}

@Test func twoWritersPreserveTagsProgressAndConflictingNotes() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    let initial = try await db.change(card: paper, snapshot: catalog.info.snapshot) {
        $0.saved = 100; $0.opened = 105; $0.tags = ["待复核"]; $0.version = 1; $0.note = "原笔记"
    }
    let batch = try await db.batch()
    try await db.apply(receipt(batch, revision: 10), sent: batch, owner: owner)
    let hash = String(repeating: "f", count: 64)
    try await db.change(card: paper, snapshot: catalog.info.snapshot) {
        $0.note = "本机笔记"; $0.version = 2; $0.tags = ["RAG"]
        $0.pdfPosition = PDFPosition(sha256: hash, page: 6, at: 1011)
    }
    var web = initial
    web.read = true
    web.note = "网页笔记"
    web.version = 2
    web.tags?.append("NLP")
    web.pdfPosition = PDFPosition(sha256: hash, page: 3, at: 1010, first: 2, last: 4)
    let sent = try await db.batch()
    let change = remote(web, 11)
    try await db.apply(.init(cursor: 11, more: false, changes: [change], conflicts: [change], accepted: []), sent: sent, owner: owner)
    let snapshot = try await db.snapshot()
    let entry = try #require(snapshot.entries[paper.id])
    #expect(entry.note == "网页笔记")
    #expect(entry.read && entry.tags == ["NLP", "RAG"])
    #expect(entry.pdfPosition?.page == 6)
    #expect(entry.pdfPosition?.match(hash, first: 2, last: 4)?.page == 3)
    #expect(snapshot.pending == 1)
    let conflict = try #require(snapshot.conflicts.first)
    try await db.resolve(conflict, keepLocal: true)
    let after = try await db.snapshot()
    #expect(after.conflicts.isEmpty)
    #expect(after.entries[paper.id]?.note == "本机笔记")
    #expect(after.entries[paper.id]?.version == 3)
    #expect(try await db.batch().edits.first?.base == 11)
}

@Test func cancellationTombstonesAndInvalidPagesAreAtomic() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    let entry = LibraryEntry(card: paper, snapshot: catalog.info.snapshot)
    let first = try await db.batch()
    let valid = remote(entry, 1)
    var bad = remote(entry, 2)
    var invalid = entry
    invalid.note = String(repeating: "字", count: 64001)
    bad.value = .paper(invalid)
    await #expect(throws: LibraryError.oversized) {
        try await db.apply(.init(cursor: 2, more: false, changes: [valid, bad], conflicts: [], accepted: []), sent: first, owner: owner)
    }
    #expect(try await db.batch().cursor == 0)
    #expect(try await db.snapshot().entries.isEmpty)
    try await db.apply(receipt(first, revision: 1, changes: [valid]), sent: first, owner: owner)
    let stored = try #require(try await db.snapshot().entries[paper.id])
    try await db.remove(.paper(stored))
    let sent = try await db.batch()
    let wire = String(decoding: try JSONEncoder().encode(sent), as: UTF8.self)
    #expect(wire.contains("\"value\":null"))
    try await db.apply(receipt(sent, revision: 2), sent: sent, owner: owner)
    #expect(try await db.importMissing([.paper(entry)]) == 0)
    #expect(try await db.snapshot().entries.isEmpty)
}
