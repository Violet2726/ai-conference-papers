import Foundation
import CPlatform
import Testing
@testable import PapersCore

private let owner = UUID().uuidString.lowercased()
private func stores(_ directory: URL) async throws -> (Catalog, Paper, LibraryStore) {
    let catalog = try testCatalog()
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

@Test func serverRestoreReviewFollowsTheLocalAccountAcrossRestarts() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    try await db.change(card: paper, snapshot: catalog.info.snapshot) { $0.note = "retain"; $0.version = 1 }
    let sent = try await db.batch()
    try await db.setSyncReview(true)
    let reopened = try LibraryStore(directory: directory, owner: owner)
    #expect(try await reopened.requiresSyncReview())
    #expect(try await reopened.verify().pending == 1)
    #expect(try await reopened.batch().edits.first?.mutation == sent.edits.first?.mutation)
    let other = try LibraryStore(directory: directory, owner: UUID().uuidString.lowercased())
    #expect(try await !other.requiresSyncReview())
    try await reopened.setSyncReview(false)
    #expect(try await !db.requiresSyncReview())
    #expect(try await reopened.snapshot().entries[paper.id]?.note == "retain")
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

@Test(arguments: [false, true])
func lostReplyMustNotUndoTheReadersLaterEdits(anotherWriter: Bool) async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    let pin = catalog.info.snapshot
    try await db.change(card: paper, snapshot: pin) {
        try $0.updateNote("original", replacing: "", version: 0, at: 10)
    }
    let initial = try await db.batch()
    try await db.apply(receipt(initial, revision: 1), sent: initial, owner: owner)
    try await db.change(card: paper, snapshot: pin) {
        try $0.updateNote("withdrawn", replacing: "original", version: 1, at: 20)
        try $0.setTag("temporary", included: true, at: 20)
    }
    // The server commits, the response never arrives. A later attempt
    // with different contents never reaches the server at all.
    let submitted = try await db.batch()
    let first = try #require(submitted.edits.first)
    try await db.change(card: paper, snapshot: pin) {
        try $0.updateNote("original", replacing: "withdrawn", version: 2, at: 30)
        try $0.setTag("temporary", included: false, at: 30)
    }
    _ = try await db.batch()
    try await db.change(card: paper, snapshot: pin) { $0.read = true }
    let reopened = try LibraryStore(directory: directory, owner: owner)
    let retry = try await reopened.batch()
    // A subsequent edit on another device would hide the original
    // mutation ID. In that case the two notes must be reviewable.
    var posted = try #require(first.value)
    if anotherWriter, case .paper(var item) = posted {
        item.opened = 40
        posted = .paper(item)
    }
    let remote = SyncResult.Remote(table: first.table, key: first.key,
                                   mutation: anotherWriter ? UUID().uuidString.lowercased() : first.mutation,
                                   value: posted, revision: anotherWriter ? 3 : 2)
    try await reopened.apply(.init(cursor: remote.revision, more: false, changes: [remote], conflicts: [remote],
                                    accepted: []), sent: retry, owner: owner)
    let snapshot = try await reopened.snapshot()
    let entry = try #require(snapshot.entries[paper.id])
    if anotherWriter {
        let conflict = try #require(snapshot.conflicts.first)
        #expect(conflict.local == retry.edits.first?.value && conflict.remote == posted)
        #expect(entry.read && entry.opened == 40)
        #expect(entry.tags == nil)
        try await reopened.resolve(conflict, choosing: .useLocal)
        let resolved = try await reopened.snapshot()
        #expect(resolved.entries[paper.id]?.note == "original")
        #expect(resolved.entries[paper.id]?.opened == 40)
        #expect(resolved.entries[paper.id]?.tags == nil)
        return
    }
    #expect(entry.note == "original" && entry.version == 3)
    #expect(entry.tags == nil && entry.read)
    #expect(snapshot.pending == 1 && snapshot.conflicts.isEmpty)
    let next = try await reopened.batch()
    #expect(next.edits.first?.base == 2)
    #expect(next.edits.first?.mutation == retry.edits.first?.mutation)
    try await reopened.apply(receipt(next, revision: 3), sent: next, owner: owner)
    #expect(try await LibraryStore(directory: directory, owner: owner).verify().pending == 0)
    let disk = try PrivateDatabase(directory.appending(path: owner + ".sqlite"))
    #expect(try disk.get("local/sent/papers/" + paper.id) == nil)
}

@Test func resumingAFullPDFDoesNotRestoreExcerptsClearedByAnotherDevice() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    let hash = String(repeating: "a", count: 64)
    let origin = PDFFile.Origin(title: paper.title, paper: paper.id, kind: .bilingual,
                                task: UUID().uuidString.lowercased(), hash: hash, first: 2, last: 4)
    var download = PDFFile(origin: origin, digest: String(repeating: "d", count: 64), pages: 3,
                           bytes: 4096, added: .now)
    download.visited = 33
    download.page = 2
    download.x = 0.17; download.y = 0.42; download.region = 1; download.widthRatio = 2
    let folder = directory.appending(path: "PDF").appending(path: owner)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    let manifest = folder.appending(path: "index.json")
    var fullFile = PDFFile(origin: .init(title: paper.title, paper: paper.id), digest: hash,
                           pages: 12, bytes: 4096, added: .now)
    fullFile.visited = 31
    fullFile.page = 10
    let translation = PDFFile.Origin(title: paper.title, paper: paper.id, kind: .monolingual,
                                     task: UUID().uuidString.lowercased(), hash: hash)
    var other = PDFFile(origin: translation, digest: String(repeating: "c", count: 64),
                        pages: 12, bytes: 4096, added: .now)
    other.visited = 30
    other.page = 6
    try JSONEncoder().encode([download, fullFile, other]).write(to: manifest)
    let excerpt = PDFPosition(sha256: hash, page: 3, at: 33, first: 2, last: 4)
    let full = PDFPosition(sha256: hash, page: 10, at: 31)
    let initial = try await db.change(card: paper, snapshot: catalog.info.snapshot) {
        $0.saved = 1; $0.opened = 33; $0.note = "笔记"; $0.version = 1
        $0.pdfPosition = full.merged(with: excerpt)
    }
    let batch = try await db.batch()
    try await db.apply(receipt(batch, revision: 1), sent: batch, owner: owner)
    let resumed = PDFPosition(sha256: hash, page: 11, at: 37)
    try await db.saveReading(fullFile, viewport: .init(page: 11, widthRatio: 1.9), at: 37,
                             card: paper, snapshot: catalog.info.snapshot)
    var cleared = initial
    cleared.opened = 0
    cleared.pdfPosition = nil
    let change = remote(cleared, 2)
    let sent = try await db.batch()
    try await db.apply(.init(cursor: 2, more: false, changes: [change], conflicts: [change], accepted: []),
                       sent: sent, owner: owner)
    let reopened = try LibraryStore(directory: directory, owner: owner)
    let snapshot = try await reopened.snapshot()
    let entry = try #require(snapshot.entries[paper.id])
    #expect(entry.pdfPosition == resumed)
    #expect(!FileManager.default.fileExists(atPath: manifest.path))
    let files = try await reopened.pdfFiles()
    let clearedFile = try #require(files.first { $0.id == download.id })
    let recent = try #require(snapshot.mostRecentlyRead(in: files))
    #expect(recent.id == fullFile.id && recent.page == 11 && recent.widthRatio == 1.9)
    #expect(snapshot.mostRecentlyRead(in: files.filter { $0.id != fullFile.id }) == nil)
    #expect(files.first { $0.id == other.id }?.visited == 0)
    #expect(clearedFile.id == download.id && clearedFile.visited == 0 && clearedFile.page == 1)
    #expect(clearedFile.point == nil && clearedFile.region == nil && clearedFile.widthRatio == nil)
    #expect(entry.note == "笔记" && entry.saved == 1)
    let retry = try await reopened.batch()
    #expect(retry.edits.first?.base == 2)
    #expect(retry.edits.first?.value == .paper(entry))
}

private func runSQL(_ sql: String, in folder: URL) throws {
    var handle: OpaquePointer?
    defer { sqlite3_close(handle) }
    let file = folder.appending(path: owner + ".sqlite")
    guard sqlite3_open_v2(file.path, &handle, SQLITE_OPEN_READWRITE, nil) == SQLITE_OK,
          sqlite3_exec(handle, sql, nil, nil, nil) == SQLITE_OK else { throw LibraryError.storage }
}

@Test func pdfAndLibraryProgressCommitOrRollBackWithTheCursor() async throws {
    let directory = URL.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    let pin = catalog.info.snapshot
    let bytes = Data("%PDF-1.7\n".utf8)
    let file = PDFFile(origin: .init(title: paper.title, paper: paper.id), digest: fingerprint(bytes),
                       pages: 8, bytes: bytes.count, added: .now)
    let folder = db.pdfDirectory
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    let staging = folder.appending(path: UUID().uuidString + ".part")
    try bytes.write(to: staging)
    _ = try await db.installPDF(file, from: staging)
    try await db.change(card: paper, snapshot: pin) {
        $0.saved = 1; $0.note = "保留"; $0.version = 1; $0.tags = ["重要"]
    }
    let read = ReadingViewport(page: 7, point: PDFPoint(x: 0.2, y: 0.8), widthRatio: 2, region: 1)
    try await db.saveReading(file, viewport: read, at: 48, card: paper, snapshot: String(repeating: "1", count: 64))
    #expect(try await db.snapshot().entries[paper.id]?.snapshot == pin)
    let before = try await db.pdfFiles()
    #expect(before.first?.startPosition(in: nil) == read)
    let batch = try await db.batch()
    #expect(batch.edits.count == 1 && batch.edits.first?.table == "papers")
    try await db.apply(receipt(batch, revision: 1), sent: batch, owner: owner)

    // Fail after changing the device-local viewport but before the paper can commit.
    try runSQL("""
        CREATE TRIGGER fail_paper BEFORE INSERT ON records WHEN NEW.slot GLOB 'papers/*'
        BEGIN SELECT RAISE(ABORT, 'paper'); END
        """, in: directory)
    await #expect(throws: LibraryError.storage) {
        try await db.saveReading(file, viewport: .init(page: 8), at: 55, card: paper, snapshot: pin)
    }
    await #expect(throws: LibraryError.storage) { try await db.clearHistory() }
    #expect(try await db.pdfFiles() == before)
    try runSQL("DROP TRIGGER fail_paper", in: directory)

    let state = try await db.snapshot()
    var cleared = try #require(state.entries[paper.id])
    #expect(cleared.pdfPosition?.page == 7)
    cleared.opened = 0
    cleared.pdfPosition = nil
    let request = try await db.batch()
    let result = SyncResult(cursor: 2, more: false, changes: [remote(cleared, 2)], conflicts: [], accepted: [])
    try runSQL("""
        CREATE TRIGGER fail_cursor BEFORE INSERT ON records WHEN NEW.slot='cursor'
        BEGIN SELECT RAISE(ABORT, 'cursor'); END
        """, in: directory)
    await #expect(throws: LibraryError.storage) { try await db.apply(result, sent: request, owner: owner) }
    #expect(try await db.pdfFiles() == before)
    #expect(try await db.snapshot().entries == state.entries)
    let reopened = try LibraryStore(directory: directory, owner: owner)
    #expect(try await reopened.pdfFiles() == before)
    #expect(try await reopened.batch().cursor == request.cursor)
    try runSQL("DROP TRIGGER fail_cursor", in: directory)
    try await reopened.apply(result, sent: request, owner: owner)
    let fresh = try LibraryStore(directory: directory, owner: owner)
    #expect(try await fresh.batch().cursor == 2)
    #expect(try await fresh.snapshot().entries[paper.id] == cleared)
    #expect(try await fresh.pdfFiles() == [file])
    try file.verifyContents(at: folder.appending(path: file.digest + ".pdf"))
    #expect(try await LibraryStore(directory: directory).pdfFiles().isEmpty)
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
    try await db.resolve(conflict, choosing: .useLocal)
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
@Test func interruptedImportAndPartialReceiptsLeaveMemoryInStepWithDisk() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    let other = try await catalog.paper(id: "aaai-2023-25070")
    let pin = catalog.info.snapshot
    var a = LibraryEntry(card: paper, snapshot: pin)
    var b = LibraryEntry(card: other, snapshot: pin)
    a.saved = 20
    b.saved = 25
    #expect(try await db.snapshot().entries.isEmpty)
    let forged = SavedSearch(id: pin, snapshot: pin, query: Query("retrieval"), at: 12, pinned: true)
    await #expect(throws: LibraryError.invalid) {
        _ = try await db.importMissing([.paper(a), .query(forged)])
    }
    #expect(try await db.snapshot().entries.isEmpty)
    #expect(try await db.batch().edits.isEmpty)
    #expect(try await db.importMissing([.paper(a), .paper(b)]) == 2)
    let sent = try await db.batch()
    #expect(sent.edits.map(\.key) == [paper.id, other.id])
    let first = remote(a, 1)
    // A truncated response can still contain the second upload in its
    // feed. A tombstone using its UUID cannot acknowledge that saved paper.
    let pending = try #require(sent.edits.last)
    let wrong = SyncResult.Remote(table: pending.table, key: pending.key, mutation: pending.mutation,
                                  value: nil, revision: 2)
    await #expect(throws: LibraryError.invalid) {
        try await db.apply(.init(cursor: 2, more: false, changes: [first, wrong], conflicts: [first],
                                 accepted: []), sent: sent, owner: owner)
    }
    let untouched = try await LibraryStore(directory: directory, owner: owner).batch()
    #expect(untouched.cursor == 0 && untouched.edits.map(\.mutation) == sent.edits.map(\.mutation))
    #expect(try await db.snapshot().entries[other.id] == b)
    // Simulate the Web response stopping at its byte budget. The conflict
    // resolves to the same content. The next edit has not been evaluated.
    try await db.apply(.init(cursor: 1, more: false, changes: [first], conflicts: [first], accepted: []),
                       sent: sent, owner: owner)
    let next = try await db.batch()
    #expect(next.edits.map(\.key) == [other.id])
    #expect(try await db.snapshot().pending == 1)
    try await db.apply(receipt(next, revision: 2), sent: next, owner: owner)
    let memory = try await db.snapshot()
    let disk = try await LibraryStore(directory: directory, owner: owner).snapshot()
    #expect(memory.entries == disk.entries)
    #expect(memory.pending == 0 && disk.pending == 0)
    #expect(memory.conflicts.isEmpty)
}

@Test func unorderedPagesAndMissingAcknowledgementsNeverAdvanceTheCursor() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    let other = try await catalog.paper(id: "aaai-2023-25070")
    let pin = catalog.info.snapshot
    let initial = try await db.batch()
    let changes = [remote(LibraryEntry(card: paper, snapshot: pin), 3),
                   remote(LibraryEntry(card: other, snapshot: pin), 2)]
    await #expect(throws: LibraryError.invalid) {
        try await db.apply(receipt(initial, revision: 0, changes: changes), sent: initial, owner: owner)
    }
    #expect(try await db.batch().cursor == 0)
    try await db.change(card: paper, snapshot: pin) { $0.note = "待复核"; $0.version = 1 }
    let pending = try await db.batch()
    let edit = try #require(pending.edits.first)
    let ack = SyncResult.Receipt(mutation: edit.mutation, revision: 1)
    for invalid in [[], [ack, ack]] {
        await #expect(throws: LibraryError.invalid) {
            try await db.apply(.init(cursor: 0, more: false, changes: [], conflicts: [], accepted: invalid),
                               sent: pending, owner: owner)
        }
    }
    #expect(try await db.batch().edits.first?.mutation == edit.mutation)
    #expect(try await db.snapshot().entries[paper.id]?.note == "待复核")
}

@Test func cleanRecordRemembersTheServerBaseWhenReopened() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    let pin = catalog.info.snapshot
    var entry = try await db.change(card: paper, snapshot: pin) {
        $0.note = "保留"; $0.version = 1; $0.tags = ["已看", "复现"]
    }
    let batch = try await db.batch()
    try await db.apply(receipt(batch, revision: 1), sent: batch, owner: owner)
    let reboot = try LibraryStore(directory: directory, owner: owner)
    try await reboot.change(card: paper, snapshot: pin) { $0.tags = ["复现"] }
    let sent = try await reboot.batch()
    entry.note = "网页编辑"; entry.version = 2; entry.tags?.append("ACL")
    let web = remote(entry, 2)
    try await reboot.apply(.init(cursor: 2, more: false, changes: [web], conflicts: [web], accepted: []),
                           sent: sent, owner: owner)
    let state = try await reboot.snapshot()
    #expect(state.conflicts.isEmpty)
    #expect(state.entries[paper.id]?.note == "网页编辑")
    #expect(state.entries[paper.id]?.tags == ["复现", "ACL"])
    #expect(state.pending == 1)
}
@Test func sameVersionDifferentTextCannotOverwriteAReviewersChanges() async throws {
    let catalog = try testCatalog()
    let paper = try await catalog.paper(id: "acl-2023-short.133")
    var entry = LibraryEntry(card: paper, snapshot: catalog.info.snapshot)
    try entry.updateNote("TableQA", replacing: "", version: 0, at: 2)
    try entry.updateNote("TableQA", replacing: "", version: 0, at: 3)
    #expect(entry.version == 1 && entry.modified == 2)
    #expect(throws: LibraryError.conflict) {
        try entry.updateNote("Replaced", replacing: "Retrieval", version: 1, at: 4)
    }
    try entry.setTag("  待复核  ", included: true, at: 5)
    try entry.setTag("待复核", included: true, at: 6)
    #expect(entry.note == "TableQA" && entry.tags == ["待复核"] && entry.saved == 5)
    try entry.setTag("待复核", included: false, at: 7)
    try entry.setTag("待复核", included: false, at: 8)
    #expect(entry.tags == nil && entry.saved == 5)
    #expect(throws: LibraryError.oversized) {
        try entry.setTag(String(repeating: "📝", count: 33), included: true, at: 9)
    }
}

@Test func noteEditsAndReceiptsPreserveTheExactUnicodeSource() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    let pin = catalog.info.snapshot
    // Swift treats the angstrom sign and A with ring as equivalent. The editor
    // must still be able to reproduce exactly what the reader selected.
    let old = "λ = 3 \u{212B}", replacement = "λ = 3 A\u{030A}"
    #expect(old == replacement)
    let entry = try await db.change(card: paper, snapshot: pin) {
        try $0.updateNote(old, replacing: "", version: 0, at: 1)
    }
    let initial = try await db.batch()
    try await db.apply(receipt(initial, revision: 1), sent: initial, owner: owner)
    // Even if versions and timestamps coincide, another base text is stale.
    var other = entry
    other.note = replacement
    #expect(other != entry)
    #expect(throws: LibraryError.conflict) {
        try other.updateNote("correction", replacing: old, version: 1, at: 2)
    }
    let changed = try await db.change(card: paper, snapshot: pin) {
        try $0.updateNote(replacement, replacing: old, version: 1, at: 2)
    }
    #expect(changed.version == 2 && changed.modified == 2)
    let after = try await db.batch()
    let edit = try #require(after.edits.first)
    let payload = try JSONSerialization.jsonObject(with: JSONEncoder().encode(edit)) as? [String: Any]
    let encoded = try #require((payload?["value"] as? [String: Any])?["note"] as? String)
    #expect(encoded.utf8.elementsEqual(replacement.utf8))
    try await db.apply(receipt(after, revision: 2), sent: after, owner: owner)
    let reboot = try LibraryStore(directory: directory, owner: owner)
    let snapshot = try await reboot.snapshot()
    #expect(snapshot.entries[paper.id]?.note.utf8.elementsEqual(replacement.utf8) == true)
    #expect(snapshot.pending == 0)
}

@Test func combiningNotesKeepsOtherEditsButRefusesASecondConcurrentChange() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    var web = try await db.change(card: paper, snapshot: catalog.info.snapshot) {
        try $0.updateNote("初稿", replacing: "", version: 0, at: 1)
    }
    let initial = try await db.batch()
    try await db.apply(receipt(initial, revision: 1), sent: initial, owner: owner)
    try await db.change(card: paper, snapshot: web.snapshot) {
        try $0.updateNote("对照公式", replacing: "初稿", version: 1, at: 2)
    }
    try web.updateNote("核对数据", replacing: "初稿", version: 1, at: 3)
    let sent = try await db.batch()
    let change = remote(web, 2)
    try await db.apply(.init(cursor: 2, more: false, changes: [change], conflicts: [change], accepted: []),
                       sent: sent, owner: owner)
    let dispute = try #require(try await db.snapshot().conflicts.first)
    let different = LibraryConflict(id: dispute.id, table: dispute.table, key: dispute.key,
                                    local: nil, remote: dispute.remote)
    await #expect(throws: LibraryError.conflict) { try await db.resolve(different, choosing: .keepCurrent) }
    await #expect(throws: LibraryError.conflict) { try await db.resolve(different, choosing: .useLocal) }
    try await db.change(card: paper, snapshot: web.snapshot) {
        try $0.setTag("核对", included: true, at: 4)
        try $0.updateNote("其他改动", replacing: "核对数据", version: 2, at: 4)
    }
    await #expect(throws: LibraryError.conflict) { try await db.resolve(dispute, choosing: .combineNotes) }
    await #expect(throws: LibraryError.conflict) { try await db.resolve(dispute, choosing: .useLocal) }
    #expect(try await db.snapshot().conflicts.count == 1)
    try await db.change(card: paper, snapshot: web.snapshot) {
        try $0.updateNote("核对数据", replacing: "其他改动", version: 3, at: 5)
    }
    try await db.resolve(dispute, choosing: .combineNotes)
    let state = try await db.snapshot()
    #expect(state.entries[paper.id]?.note == "核对数据\n\n对照公式")
    #expect(state.entries[paper.id]?.tags == ["核对"])
    #expect(state.entries[paper.id]?.version == 5)
    #expect(state.conflicts.isEmpty && state.pending == 1)
    let reboot = try LibraryStore(directory: directory, owner: owner)
    await #expect(throws: LibraryError.conflict) { try await reboot.resolve(dispute, choosing: .useLocal) }
    let recovered = try await reboot.verify()
    #expect(recovered.conflicts.isEmpty && recovered.entries[paper.id] == state.entries[paper.id])
    #expect(try await reboot.batch().edits.first?.base == 2)
}

@Test func restoringAfterAWebDeletionUsesTheLatestRevisionOnlyOnce() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    let snapshot = catalog.info.snapshot
    try await db.change(card: paper, snapshot: snapshot) { $0.note = "original"; $0.version = 1 }
    let initial = try await db.batch()
    try await db.apply(receipt(initial, revision: 1), sent: initial, owner: owner)
    try await db.change(card: paper, snapshot: snapshot) { $0.note = "local"; $0.version = 2 }
    let sent = try await db.batch()
    let tombstone = SyncResult.Remote(table: "papers", key: paper.id, mutation: UUID().uuidString.lowercased(),
                                      value: nil, revision: 2)
    try await db.apply(.init(cursor: 2, more: false, changes: [tombstone], conflicts: [tombstone], accepted: []),
                       sent: sent, owner: owner)
    let dispute = try #require(try await db.snapshot().conflicts.first)
    try await db.resolve(dispute, choosing: .useLocal)
    #expect(try await db.snapshot().entries[paper.id]?.note == "local")
    let restored = try await db.batch()
    #expect(restored.edits.first?.base == 2)
    #expect(restored.edits.first?.mutation != sent.edits.first?.mutation)
    await #expect(throws: LibraryError.conflict) { try await db.resolve(dispute, choosing: .useLocal) }
}

@Test func inconsistentChangeCannotAcknowledgeOrReplaceAPendingNote() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let (catalog, paper, db) = try await stores(directory)
    let value = try await db.change(card: paper, snapshot: catalog.info.snapshot) {
        $0.note = "保存原文"; $0.version = 1
    }
    let batch = try await db.batch()
    let mutation = try #require(batch.edits.first?.mutation)
    var changed = value
    changed.note = "错误内容"
    let row = SyncResult.Remote(table: "papers", key: value.id, mutation: mutation, value: .paper(changed), revision: 1)
    await #expect(throws: LibraryError.invalid) {
        try await db.apply(receipt(batch, revision: 1, changes: [row]), sent: batch, owner: owner)
    }
    let reopened = try LibraryStore(directory: directory, owner: owner)
    let pending = try await reopened.batch()
    #expect(pending.cursor == 0)
    #expect(pending.edits.first?.mutation == mutation)
    #expect(try await reopened.snapshot().entries[value.id]?.note == value.note)
    var verified = row
    verified.value = .paper(value)
    try await reopened.apply(receipt(batch, revision: 1, changes: [verified]), sent: batch, owner: owner)
    #expect(try await reopened.batch().edits.isEmpty)
}

@Test func missingPayloadIsNeverATombstone() throws {
    let id = UUID().uuidString.lowercased()
    let data = Data(#"{"table":"papers","key":"acl-2023-short.133","mutation":"\#(id)","revision":1}"#.utf8)
    #expect(throws: DecodingError.self) {
        try JSONDecoder().decode(SyncResult.Remote.self, from: data)
    }
    let row = SyncResult.Remote(table: "papers", key: "acl-2023-short.133", mutation: id, value: nil, revision: 1)
    let wire = try JSONEncoder().encode(row)
    #expect(try JSONDecoder().decode(SyncResult.Remote.self, from: wire).value == nil)
}

@Test func simultaneousScopesAreStableAcrossLocalAndRemoteReaderProgress() async throws {
    let catalog = try testCatalog()
    let paper = try await catalog.paper(id: "acl-2023-short.133")
    var source = LibraryEntry(card: paper, snapshot: catalog.info.snapshot)
    source.opened = 12
    let hash = String(repeating: "9", count: 64)
    let full = PDFPosition(sha256: hash, page: 7, at: 41)
    let excerpt = PDFPosition(sha256: hash, page: 4, at: 41, first: 2, last: 5)
    for (a, b) in [(full, excerpt), (excerpt, full)] {
        var left = source
        var right = source
        left.pdfPosition = a
        right.pdfPosition = b
        let result = try Reconciliation.resolve(table: "papers", base: .paper(source), local: .paper(left), remote: .paper(right))
        guard case .paper(let record) = result.value else { Issue.record("No merged record"); return }
        #expect(record.pdfPosition == a.merged(with: b))
        #expect(record.pdfPosition?.page == 4 && record.pdfPosition?.others == [full])
    }
}
