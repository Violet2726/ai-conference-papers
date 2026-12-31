import Foundation
import Testing
@testable import PapersCore

@Test func compareVerifiedLibraryAcrossBuildsWithoutUploadingPrivateState() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let db = try testCatalog()
    let paper = try await db.paper(id: "acl-2023-short.133")
    let checksum = "d4e9e7ebb223af1fcdb4933e9a177e62a304647576984bcba6615bd6212b2358"
    let owner = UUID().uuidString.lowercased()
    let store = try LibraryStore(directory: directory, owner: owner)
    var file = PDFFile(origin: .init(title: paper.title, paper: paper.id), digest: checksum,
                       pages: 10, bytes: 269586, added: .now)
    file.page = 3
    file.visited = 400
    try await store.change(card: paper, snapshot: db.info.snapshot) {
        $0.saved = 123
        $0.read = true
        $0.tags = ["recall", "token-level"]
        $0.note = "evaluate document relevance"
        $0.version = 1
        $0.opened = 350
        $0.pdfPosition = PDFPosition(sha256: checksum, page: 3, at: 350)
    }
    let query = Query("title:retrieval")
    let key = try fingerprint(query.identityBytes(snapshot: db.info.snapshot))
    try await store.remember(query: query, id: key, snapshot: db.info.snapshot, at: 400, pinned: true)
    let before = try await LibraryCheck.make(version: "0.1.0 (10)", library: store.verify(), files: [file])
    let json = String(decoding: try JSONEncoder().encode(before), as: UTF8.self)
    for secret in ["recall", "token-level", "evaluate", "retrieval", owner, paper.id, checksum, key] {
        #expect(!json.contains(secret))
    }
    #expect(before.section(.positions)?.count == 2)
    #expect(before.section(.notes)?.count == 1)
    #expect(before.section(.searches)?.count == 1)
    try await store.saveComparison(before)
    let upgraded = try LibraryStore(directory: directory, owner: owner)
    #expect(try await upgraded.comparison() == before)
    let second = try LibraryStore(directory: directory)
    #expect(try await second.comparison() == nil)
    let values = try await upgraded.batch().edits.map(\.table).sorted()
    #expect(values == ["papers", "queries"])
    let snapshot = try await upgraded.verify()
    try LibraryBackup.export(snapshot) { bytes in
        let checked = try LibraryBackup.read(bytes)
        #expect(checked.count == 2)
        #expect(!String(decoding: bytes, as: UTF8.self).contains(before.sections[0].digest))
    }
    try await upgraded.change(card: paper, snapshot: db.info.snapshot) {
        $0.opened += 5
        $0.tags?.reverse()
    }
    let again = try await LibraryCheck.make(version: "0.1.0 (11)", library: upgraded.verify(), files: [file])
    #expect(before.sections == again.sections)
    try await upgraded.change(card: paper, snapshot: db.info.snapshot) {
        $0.note += "?"
        $0.version += 1
    }
    file.page = 8
    let changed = try await LibraryCheck.make(version: "0.1.0 (11)", library: upgraded.verify(), files: [file])
    #expect(changed.section(.notes)?.count == before.section(.notes)?.count)
    #expect(changed.sections.filter { before.section($0.id) != $0 }.map(\.id) == [.notes, .positions])
    let noDownload = try await LibraryCheck.make(version: "0.1.0 (11)", library: upgraded.verify(), files: [])
    #expect(noDownload.section(.files)?.count == 0)
    #expect(noDownload.section(.positions)?.count == 1)
    try await upgraded.saveComparison(nil)
    #expect(try await upgraded.comparison() == nil)
    #expect(try await upgraded.verify().entries[paper.id]?.read == true)
}

@Test func verificationRejectsValidSQLitePagesWithMisfiledRows() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let catalog = try testCatalog()
    let paper = try await catalog.paper(id: "acl-2023-short.133")
    let owner = UUID().uuidString.lowercased()
    let store = try LibraryStore(directory: directory, owner: owner)
    try await store.change(card: paper, snapshot: catalog.info.snapshot) { $0.saved = 101 }
    let disk = try PrivateDatabase(directory.appending(path: owner + ".sqlite"))
    let key = "papers/" + paper.id
    let stored = try disk.get(key)
    let bytes = try #require(stored)
    // Reproduce an incorrect outbox bit and an otherwise valid record copied
    // onto an unrelated key. Neither breaks the SQLite page structure.
    try disk.put(key, bytes, pending: false)
    try disk.verify()
    await #expect(throws: LibraryError.invalid) { try await store.verify() }
    try disk.put(key, bytes, pending: true)
    let other = "papers/aaai-2023-25070"
    try disk.put(other, bytes, pending: true)
    try disk.verify()
    await #expect(throws: LibraryError.invalid) { try await store.verify() }
    await #expect(throws: LibraryError.invalid) { try await store.batch() }
    try disk.delete(other)
    #expect(try await store.verify().pending == 1)
}
