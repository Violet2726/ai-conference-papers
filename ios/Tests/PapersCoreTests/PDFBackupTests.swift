import Foundation
import Testing
@testable import PapersCore

private let aclDigest = "d4e9e7ebb223af1fcdb4933e9a177e62a304647576984bcba6615bd6212b2358"

@Test func offlineIndexPreservesDocumentRelationsAndFocus() async throws {
    let db = try testCatalog()
    let paper = try await db.paper(id: "acl-2023-short.133")
    let origin = PDFFile.Origin(title: paper.title, paper: paper.id)
    var file = PDFFile(origin: origin, digest: aclDigest, pages: 10, bytes: 269586, added: Date())
    file.x = 0.76
    file.y = 0.51
    file.widthRatio = 2.46
    file.region = 1
    file.page = 2
    file.visited = 101
    let data = try PDFBackup.export([file])
    let restored = try PDFBackup.read(data)
    #expect(restored == [file])
    let item = try #require(restored.first)
    #expect(item.startPosition(in: nil).region == 1)
    var entry = LibraryEntry(card: paper, snapshot: db.info.snapshot)
    entry.pdfPosition = PDFPosition(sha256: aclDigest, page: 9, at: 100)
    #expect(item.startPosition(in: entry).page == 2)
    entry.pdfPosition = PDFPosition(sha256: aclDigest, page: 9, at: 102)
    #expect(item.startPosition(in: entry) == ReadingViewport(page: 9))
    #expect(throws: LibraryError.invalid) { try PDFBackup.validate([file, file]) }
    file.widthRatio = 500
    #expect(throws: LibraryError.invalid) { try PDFBackup.validate([file]) }
}

@Test func rejectInvalidPDFFileNamesRangesAndSources() throws {
    func item(_ origin: PDFFile.Origin, digest: String = aclDigest) -> PDFFile {
        PDFFile(origin: origin, digest: digest, pages: 2, bytes: 1024, added: .now)
    }
    let task = UUID().uuidString.lowercased()
    let hash = String(repeating: "c", count: 64)
    let translated = PDFFile.Origin(title: "译文", kind: .monolingual, task: task, hash: hash, first: 3, last: 4)
    let file = item(translated)
    try PDFBackup.validate([file])
    let other = PDFPosition.Copy(id: task, kind: "bilingual", point: .init(x: 0.62, y: 0.45))
    let place = PDFPosition(sha256: hash, page: 4, at: 1, first: 3, last: 4, copy: other)
    #expect(file.position(for: place)?.page == 2)
    #expect(abs((file.position(for: place)?.point?.x ?? 0) - 0.24) < 0.0001)
    #expect(file.position(for: PDFPosition(sha256: hash, page: 5, at: 90)) == nil)
    #expect(throws: LibraryError.invalid) { try PDFBackup.validate([item(translated, digest: "../outside")]) }
    #expect(throws: LibraryError.invalid) { try PDFBackup.validate([item(.init(title: "异常", paper: "../abc"))]) }
    var changed = translated
    changed.last = 5
    #expect(throws: LibraryError.invalid) { try PDFBackup.validate([item(changed)]) }
    changed.first = Int.max
    #expect(throws: LibraryError.invalid) { try PDFBackup.validate([item(changed)]) }
    changed = translated
    changed.hash = nil
    #expect(throws: LibraryError.invalid) { try PDFBackup.validate([item(changed)]) }
}

@Test func resumeChoosesOnlyTheExactAvailableEditionAndUsesItsSyncedPage() async throws {
    let db = try testCatalog()
    let paper = try await db.paper(id: "acl-2023-short.133")
    let task = UUID().uuidString.lowercased()
    func copy(_ kind: PDFKind, task id: String, first: Int = 4, hash: String = aclDigest) -> PDFFile {
        let origin = PDFFile.Origin(title: paper.title, paper: paper.id, kind: kind,
                                    task: id, hash: hash, first: first, last: first + 3)
        return PDFFile(origin: origin, digest: String(repeating: kind == .bilingual ? "a" : "b", count: 64),
                       pages: 4, bytes: 4096, added: .now)
    }
    var original = PDFFile(origin: .init(title: paper.title, paper: paper.id), digest: aclDigest,
                           pages: 10, bytes: 269586, added: .now)
    let translated = copy(.monolingual, task: task)
    let other = copy(.bilingual, task: task)
    let fresh = copy(.monolingual, task: UUID().uuidString.lowercased())
    var data = LibrarySnapshot()
    data.entries[paper.id] = LibraryEntry(card: paper, snapshot: db.info.snapshot)
    let files = [original, other, fresh, translated]
    #expect(data.mostRecentlyRead(in: files) == nil)
    data.entries[paper.id]?.pdfPosition = PDFPosition(
        sha256: aclDigest, page: 5, at: 300, first: 4, last: 7,
        copy: .init(id: task, kind: "monolingual", point: .init(x: 0.32, y: 0.43)))
    #expect(data.mostRecentlyRead(in: files) == translated)
    #expect(translated.startPosition(in: data.entries[paper.id]).page == 2)
    #expect(data.mostRecentlyRead(in: [original, other, fresh]) == nil)
    #expect(data.lastVisit(copy(.monolingual, task: task, first: 3)) == 0)
    #expect(data.lastVisit(copy(.monolingual, task: task, hash: String(repeating: "f", count: 64))) == 0)
    original.visited = 310
    #expect(data.mostRecentlyRead(in: [translated, original]) == original)
    data.entries[paper.id]?.pdfPosition = PDFPosition(sha256: aclDigest, page: 7, at: 500)
    #expect(data.mostRecentlyRead(in: files) == files.first)
    #expect(data.lastVisit(translated) == 0)
    #expect(original.startPosition(in: data.entries[paper.id]).page == 7)
}
