import Foundation
import Testing
@testable import PapersCore

@Test func printedTitlesRequireACompleteMatchAndKeepTheLocalViewport() async throws {
    let catalog = try testCatalog()
    let first = ReadingLandmark.Line(text: "LI-RAGE: Late Interaction Retrieval Augmented Generation with Explicit",
                                    bold: true, size: 14.25, x: 0.119, y: 0.089, width: 0.76)
    let second = ReadingLandmark.Line(text: "Signals for Open-Domain Table Question Answering",
                                     bold: true, size: 14.35, x: 0.23, y: 0.108, width: 0.54)
    let header = ReadingLandmark.Line(text: "Proceedings of the 61st Annual Meeting of the Association for Computational Linguistics",
                                     bold: false, size: 8.97, x: 0.23, y: 0.946, width: 0.54)
    let suggestions = try await catalog.suggestedPapers(metadata: nil, lines: [header, first, second])
    #expect(suggestions.map(\.paper.id) == ["acl-2023-short.133"])
    let result = try #require(suggestions.first)
    #expect(result.printed)
    let card = result.paper
    let incomplete = try await catalog.suggestedPapers(metadata: card.title + " (Errata)", lines: [first])
    #expect(incomplete.isEmpty)
    let fromMetadata = try await catalog.suggestedPapers(metadata: card.title, lines: [])
    #expect(fromMetadata.map(\.paper) == [card])
    #expect(fromMetadata.first?.printed == false)
    let runs = [
        ReadingLandmark.Line(text: "LI-RAGE:", bold: false, size: 14.25, x: 0.119, y: 0.089, width: 0.108),
        ReadingLandmark.Line(text: "L", bold: false, size: 14.35, x: 0.234, y: 0.089, width: 0.016),
        ReadingLandmark.Line(text: "ate Interaction Retrieval Augmented Generation with Explicit", bold: false,
                             size: 14.25, x: 0.25, y: 0.089, width: 0.63),
        second
    ]
    let assembled = try await catalog.suggestedPapers(metadata: nil, lines: runs, editions: ["acl/2023"])
    #expect(assembled == suggestions)
    let outside = try await catalog.suggestedPapers(metadata: card.title, lines: runs, editions: ["acl/2024"])
    #expect(outside.isEmpty)
    var file = PDFFile(origin: .init(title: "short.133.pdf"),
                       digest: "d4e9e7ebb223af1fcdb4933e9a177e62a304647576984bcba6615bd6212b2358",
                       pages: 10, bytes: 269586, added: .now)
    file.page = 4
    file.widthRatio = 2.5
    file.x = 0.74
    file.y = 0.57
    file.visited = 12_345
    file.region = 1
    let linked = try file.associated(with: card)
    #expect(linked.startPosition(in: nil) == file.startPosition(in: nil))
    #expect(linked.visited == file.visited && linked.digest == file.digest && linked.added == file.added)
    #expect(linked.id != file.id && linked.origin.paper == card.id)
    try PDFBackup.validate([linked])
    #expect(throws: LibraryError.invalid) { try linked.associated(with: card) }
    let other = try await catalog.paper(id: "acl-2023-long.551")
    #expect(throws: LibraryError.invalid) { try linked.associated(with: other) }
    #expect(throws: LibraryError.invalid) { try linked.associated(with: other, replacing: other.id) }
    let corrected = try linked.associated(with: other, replacing: card.id)
    #expect(corrected.origin.paper == other.id && corrected.origin.title == other.title)
    #expect(corrected.digest == file.digest && corrected.startPosition(in: nil) == file.startPosition(in: nil))
    let translated = PDFFile(origin: .init(title: card.title, paper: card.id, kind: .bilingual, task: UUID().uuidString,
                                           hash: linked.digest), digest: String(repeating: "f", count: 64),
                             pages: 10, bytes: 1_000_000, added: .now)
    #expect(throws: LibraryError.invalid) { try translated.associated(with: other, replacing: card.id) }
}
