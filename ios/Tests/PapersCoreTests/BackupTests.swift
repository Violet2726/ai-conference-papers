import Foundation
import Testing
@testable import PapersCore

@Test func portableArchiveVerifiesContentsAndRestoresOnlyMissingRecords() async throws {
    let db = try testCatalog()
    let paper = try await db.paper(id: "acl-2023-short.133")
    let pin = db.info.snapshot
    let query = Query("跨语言 mixed / table QA")
    let key = fingerprint(try query.identityBytes(snapshot: pin))
    var state = LibrarySnapshot()
    var entry = LibraryEntry(card: paper, snapshot: pin)
    entry.saved = 10
    entry.opened = 12
    entry.tags = ["\u{00C5}", "A\u{030A}"]
    entry.note = "摘录 🧩\n第二段 / 不改写 \"ratio\":1e-05"
    entry.position = .init(snapshot: pin, section: ".abstract-block", ratio: 1.23e-5, at: 12)
    entry.pdfPosition = PDFPosition(sha256: pin, page: 2, at: 12, copy: .init(
        id: UUID().uuidString, kind: "bilingual", point: PDFPoint(x: 1e-6, y: 3.143e-8)))
    state.entries[paper.id] = entry
    state.queries = [SavedSearch(id: key, snapshot: pin, query: query, at: 3, pinned: true)]
    var files = [Data]()
    try LibraryBackup.export(state) { files.append($0) }
    #expect(files.count == 1)
    let file = try #require(files.first)
    let text = String(decoding: file, as: UTF8.self)
    #expect(text.contains(#""ratio":0.0000123"#))
    #expect(text.contains(#""x":0.000001"#))
    #expect(text.contains(#""y":3.143e-8"#))
    let records = try LibraryBackup.read(file)
    #expect(records == [.paper(entry), .query(state.queries[0])])
    var bad = file
    bad[20] ^= 1
    #expect(throws: LibraryError.invalid) { try LibraryBackup.read(bad) }
    #expect(throws: LibraryError.invalid) { try LibraryBackup.read(file.prefix(file.count - 5)) }

    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let store = try LibraryStore(directory: directory)
    #expect(try await store.importMissing(records) == 2)
    try await store.change(card: paper, snapshot: pin) { $0.note = "Keep this newer note" }
    #expect(try await store.importMissing(records) == 0)
    let fresh = try await LibraryStore(directory: directory).snapshot()
    #expect(fresh.entries[paper.id]?.note == "Keep this newer note")
    #expect(fresh.queries == state.queries)
    state.queries[0] = SavedSearch(id: key, snapshot: pin, query: Query("unrelated"), at: 3, pinned: true)
    try LibraryBackup.export(state) { files.append($0) }
    #expect(throws: LibraryError.invalid) { try LibraryBackup.read(files[1]) }
}

@Test func rejectMalformedReadingPositions() async throws {
    let db = try testCatalog()
    let paper = try await db.paper(id: "aaai-2023-25070")
    let hash = db.info.snapshot
    var entry = LibraryEntry(card: paper, snapshot: hash)
    entry.opened = 12
    entry.pdfPosition = .init(sha256: hash, page: 3, at: 12, first: 4, last: 5)
    #expect(throws: LibraryError.invalid) { try LibraryValue.paper(entry).checked() }
    entry.pdfPosition = nil
    entry.position = .init(snapshot: hash, section: ".abstract-block", ratio: 1.03, at: 12)
    #expect(throws: LibraryError.invalid) { try LibraryValue.paper(entry).checked() }
    entry.position = nil
    entry.version = Int.max
    #expect(throws: LibraryError.invalid) { try LibraryValue.paper(entry).checked() }
}
