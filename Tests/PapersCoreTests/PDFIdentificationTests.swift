import Foundation
import Testing
@testable import PapersCore

@Test func printedTitlesRequireACompleteMatchAndKeepTheLocalViewport() async throws {
    let catalog = try Catalog(url: bundled)
    let first = ReadingSection.Line(text: "LI-RAGE: Late Interaction Retrieval Augmented Generation with Explicit",
                                    bold: true, size: 14.25, x: 0.119, y: 0.089, width: 0.76)
    let second = ReadingSection.Line(text: "Signals for Open-Domain Table Question Answering",
                                     bold: true, size: 14.35, x: 0.23, y: 0.108, width: 0.54)
    let header = ReadingSection.Line(text: "Proceedings of the 61st Annual Meeting of the Association for Computational Linguistics",
                                     bold: false, size: 8.97, x: 0.23, y: 0.946, width: 0.54)
    let suggestions = try await catalog.suggestedPapers(metadata: nil, lines: [header, first, second])
    #expect(suggestions.map(\.id) == ["acl-2023-short.133"])
    let card = try #require(suggestions.first)
    let incomplete = try await catalog.suggestedPapers(metadata: card.title + " (Errata)", lines: [first])
    #expect(incomplete.isEmpty)
    let fromMetadata = try await catalog.suggestedPapers(metadata: card.title, lines: [])
    #expect(fromMetadata == suggestions)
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
}
