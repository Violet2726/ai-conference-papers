import Foundation
import Testing
@testable import PapersCore

private let aclDigest = "d4e9e7ebb223af1fcdb4933e9a177e62a304647576984bcba6615bd6212b2358"

@Test func checkEditionBytesBeforeReadingSharingOrBackup() throws {
    let dir = URL.temporaryDirectory.appending(path: UUID().uuidString, directoryHint: .isDirectory)
    let fm = FileManager.default
    try fm.createDirectory(at: dir, withIntermediateDirectories: true)
    defer { try? fm.removeItem(at: dir) }
    let path = dir.appending(path: "测试文件 1.pdf")
    let staging = dir.appending(path: "copy.part")
    var data = Data("%PDF-1.7\n".utf8)
    data.append(Data(repeating: 65, count: 2 << 20))
    try data.write(to: path)
    try Data().write(to: staging)
    let copy = try PDFFile.inspect(path, copyTo: staging)
    #expect(copy.digest == fingerprint(data))
    #expect(copy.bytes == data.count)
    #expect(try Data(contentsOf: staging) == data)
    let translated = PDFFile.Origin(title: "译文", kind: .monolingual, task: UUID().uuidString,
                                    hash: aclDigest, first: 4, last: 5)
    let file = PDFFile(origin: translated, digest: copy.digest, pages: 2, bytes: data.count, added: Date())
    try PDFBackup.validate([file])
    try file.verifyContents(at: staging)

    data[data.endIndex - 1] ^= 1
    try data.write(to: path)
    #expect(throws: PDFError.changed) { try file.verifyContents(at: path) }
    try data.dropLast().write(to: path)
    #expect(throws: PDFError.changed) { try file.verifyContents(at: path) }
    try fm.removeItem(at: path)
    #expect(throws: PDFError.unavailable) { try file.verifyContents(at: path) }
    try fm.createSymbolicLink(at: path, withDestinationURL: staging)
    #expect(throws: PDFError.changed) { try file.verifyContents(at: path) }
    #expect(throws: PDFError.unreadable) { try file.verifyContents(at: dir) }
    try file.verifyContents(at: staging)
}

@Test func cancelledPDFCheckDoesNotTouchTheFile() async {
    let task = Task {
        withUnsafeCurrentTask { $0?.cancel() }
        #expect(throws: CancellationError.self) { try PDFFile.inspect(URL.temporaryDirectory) }
    }
    await task.value
}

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

    // A later visit to another page range on a different device must
    // not hide the newest exact edition that is still available here.
    let section = PDFPosition(sha256: aclDigest, page: 6, at: 520, first: 4, last: 7,
                              copy: .init(id: task, kind: "monolingual", point: nil))
    let elsewhere = PDFPosition(sha256: aclDigest, page: 9, at: 550, first: 8, last: 10,
                                copy: .init(id: UUID().uuidString, kind: "bilingual", point: nil))
    let history = try #require(data.entries[paper.id]?.pdfPosition)
    data.entries[paper.id]?.pdfPosition = history.merged(with: section).merged(with: elsewhere)
    #expect(data.mostRecentlyRead(in: files) == translated)
    #expect(data.lastVisit(translated) == 520)
    #expect(data.lastVisit(original) == 500)
    #expect(translated.startPosition(in: data.entries[paper.id]).page == 3)
    #expect(data.mostRecentlyRead(in: [other, fresh]) == nil)
    #expect(data.mostRecentlyRead(in: [other, fresh, original]) == original)
    let sameTime = PDFPosition(sha256: aclDigest, page: 5, at: section.at)
    data.entries[paper.id]?.pdfPosition = section.merged(with: sameTime)
    #expect(data.mostRecentlyRead(in: files) == translated)
    #expect(data.mostRecentlyRead(in: files.reversed()) == translated)
    let alternate = copy(.monolingual, task: UUID().uuidString, hash: String(repeating: "f", count: 64))
    let unlinked = PDFFile(origin: .init(title: paper.title), digest: aclDigest,
                           pages: 10, bytes: 269586, added: .now)
    let groups = data.recentDownloads(in: files + [alternate, unlinked])
    #expect(groups.count == 3)
    #expect(groups.first?.first == translated)
    #expect(Set(groups.first ?? []) == Set(files))
    #expect(groups.contains([unlinked]))
    #expect(groups.contains([alternate]))
    #expect(data.mostRecentlyRead(in: [alternate, unlinked]) == nil)
}

@Test func downloadedReviewGoesWithTheVersionWithoutCopyingTermText() throws {
    let report = try JSONDecoder().decode(TranslationJob.Quality.self, from: Data(#"""
    {"semantic_review":"not_performed","level":"review",
     "coverage":{"required":27,"verified":26,"checked_pages":2,"source_pages":2},
     "page_mapping":[{"output_page":1,"source_page":6},{"output_page":2,"source_page":7}],
     "reasons":[{"code":"pdf_math_symbols","output_pages":[2]},
                {"code":"terminology_inconsistent","terminology_term_count":1,"output_pages":[1],"source_pages":[6],
                 "terminology_terms":[{"src":"private term","tgt":"私密术语","source_rows":11,"rendered_rows":5}]}]}
    """#.utf8))
    let task = UUID().uuidString.lowercased()
    func copy(_ report: TranslationJob.Quality? = nil, first: Int = 6) -> PDFFile {
        let origin = PDFFile.Origin(title: "Translated", kind: .bilingual, task: task, hash: aclDigest,
                                    first: first, last: first + 1, review: report)
        return PDFFile(origin: origin, digest: String(repeating: "e", count: 64), pages: 2, bytes: 129, added: .now)
    }
    var previous = copy()
    previous.page = 2
    previous.visited = 7
    let updated = try previous.refreshed(by: copy(report))
    #expect(previous.id == updated.id && updated.page == 2 && updated.visited == 7)
    let data = try PDFBackup.export([updated])
    #expect(!String(decoding: data, as: UTF8.self).contains("private term"))
    let reloaded = try #require(PDFBackup.read(data).first)
    let offline = try #require(reloaded.origin.review)
    #expect(offline == report.offline)
    #expect(offline.reasons.map(offline.pages(for:)) == [[7], [6]])
    #expect(offline.reasons.last?.terminology_terms == nil)
    #expect(offline.reasons.last?.terminology_term_count == 1)
    #expect(offline.coverage?.verified == 26)
    #expect(throws: LibraryError.invalid) { try PDFBackup.export([copy(report, first: 7)]) }
    #expect(throws: LibraryError.invalid) { try previous.refreshed(by: copy(report, first: 7)) }
    let original = PDFFile(origin: .init(title: "Source", review: report), digest: aclDigest,
                           pages: 2, bytes: 123, added: .now)
    #expect(throws: LibraryError.invalid) { try PDFBackup.export([original]) }
    for (from, to) in [("not_performed", "approved"), ("pdf_math_symbols", "bad code"),
                       (#""verified":26"#, #""verified":28"#),
                       (#""source_pages":[7]"#, #""source_pages":[5]"#)] {
        let edited = String(decoding: data, as: UTF8.self).replacingOccurrences(of: from, with: to)
        #expect(throws: LibraryError.invalid) { try PDFBackup.read(Data(edited.utf8)) }
    }
}

@Test func legacyPDFManifestIsAtomicAndRecoverableAcrossTheCommitBoundary() async throws {
    let directory = URL.temporaryDirectory.appending(path: UUID().uuidString)
    let files = FileManager.default
    defer { try? files.removeItem(at: directory) }
    let library = try LibraryStore(directory: directory)
    let folder = library.pdfDirectory
    try files.createDirectory(at: folder, withIntermediateDirectories: true)
    let manifest = folder.appending(path: "index.json")
    var file = PDFFile(origin: .init(title: "本机阅读"),
                       digest: aclDigest, pages: 18, bytes: 1024, added: .now)
    file.visited = 23
    file.page = 12
    let damaged = try JSONEncoder().encode([file, file])
    try damaged.write(to: manifest)
    await #expect(throws: LibraryError.invalid) { try await library.pdfFiles() }
    #expect(try Data(contentsOf: manifest) == damaged)
    let disk = try PrivateDatabase(directory.appending(path: "device.sqlite"))
    #expect(try disk.get("local/pdf/" + file.id) == nil)

    let backup = try JSONEncoder().encode([file])
    try backup.write(to: manifest)
    #expect(try await library.pdfFiles() == [file])
    #expect(!files.fileExists(atPath: manifest.path))
    // A termination after the transaction but before removing the manifest.
    try backup.write(to: manifest)
    let reopened = try LibraryStore(directory: directory)
    #expect(try await reopened.pdfFiles() == [file])
    #expect(!files.fileExists(atPath: manifest.path))
    try await reopened.clearHistory()
    #expect(try await reopened.pdfFiles().first?.visited == 0)
    // A different record under the same key must never be silently overwritten.
    try backup.write(to: manifest)
    let conflicting = try LibraryStore(directory: directory)
    await #expect(throws: LibraryError.invalid) { try await conflicting.pdfFiles() }
    #expect(try Data(contentsOf: manifest) == backup)
    let stored = try #require(try disk.get("local/pdf/" + file.id))
    #expect(try JSONDecoder().decode(PDFFile.self, from: stored).visited == 0)
}

@Test func reassigningAndRemovingIndexedCopiesPreservesTheRemainingDigest() async throws {
    let directory = URL.temporaryDirectory.appending(path: UUID().uuidString)
    let files = FileManager.default
    defer { try? files.removeItem(at: directory) }
    let library = try LibraryStore(directory: directory)
    let folder = library.pdfDirectory
    try files.createDirectory(at: folder, withIntermediateDirectories: true)
    let bytes = Data("%PDF-1.7\n".utf8)
    let file = PDFFile(origin: .init(title: "下载"), digest: fingerprint(bytes), pages: 9, bytes: bytes.count, added: .now)
    let url = folder.appending(path: file.digest + ".pdf")
    let stage = folder.appending(path: UUID().uuidString + ".part")
    try bytes.write(to: stage)
    _ = try await library.installPDF(file, from: stage)
    let catalog = try testCatalog()
    let paper = try await catalog.paper(id: "acl-2023-short.133")
    let linked = try await library.associatePDF(file, with: paper, replacing: nil)
    try await library.saveReading(linked, viewport: .init(page: 8), at: 900, card: paper, snapshot: catalog.info.snapshot)
    try bytes.write(to: stage)
    _ = try await library.installPDF(file, from: stage)
    #expect(try await library.pdfFiles().count == 2)
    try await library.removePDF(file)
    try linked.verifyContents(at: url)
    let remaining = try #require(try await library.pdfFiles().first)
    #expect(remaining.id == linked.id && remaining.page == 8)
    try await library.removePDF(linked)
    #expect(try await library.pdfFiles().isEmpty)
    #expect(!files.fileExists(atPath: url.path))
    #expect(try await library.snapshot().entries[paper.id]?.pdfPosition?.page == 8)
}
