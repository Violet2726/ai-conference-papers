import Foundation
import Testing
@testable import PapersCore

private let aclDigest = "d4e9e7ebb223af1fcdb4933e9a177e62a304647576984bcba6615bd6212b2358"

@Test func offlineIndexPreservesDocumentRelationsAndFocus() async throws {
    let db = try Catalog(url: bundled)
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
