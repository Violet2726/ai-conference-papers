import Foundation
import Testing
@testable import PapersCore

@Test func articleLocationsFollowSectionsAcrossScreenSizes() throws {
    var layout = ArticleLayout()
    layout.locate(.page, top: 0, height: 1_400)
    layout.locate(.abstract, top: 260, height: 800)
    layout.locate(.notes, top: 1_100, height: 250)
    #expect(layout.capture(top: -10, snapshot: "pin", at: 1)?.ratio == 0)
    let point = try #require(layout.capture(top: 460, snapshot: "pin", at: 2))
    #expect(point.section == ".abstract-block")
    #expect(point.ratio == 0.25)
    #expect(layout.capture(top: 1_200, snapshot: "pin", at: 3)?.section == ".notes-area")
    #expect(layout.capture(top: .nan, snapshot: "pin", at: 4) == nil)
    layout.locate(.abstract, top: 120, height: 400)
    #expect(layout.offset(for: point, snapshot: "pin") == 220)
    #expect(layout.offset(for: point, snapshot: "other") == nil)
    layout.locate(.abstract, top: 120, height: 0)
    #expect(layout.offset(for: point, snapshot: "pin") == nil)
}

@Test func delayedArticleWritesRespectNewerPositionsAndHistoryDeletion() async throws {
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let db = try Catalog(url: bundled)
    let paper = try await db.paper(id: "acl-2023-short.133")
    let storage = try LibraryStore(directory: root)
    let snapshot = db.info.snapshot
    try await storage.change(card: paper, snapshot: snapshot) { $0.saved = 1; $0.opened = 2 }
    let older = LibraryEntry.Position(snapshot: snapshot, section: ".reader-page", ratio: 0.1, at: 3)
    let point = LibraryEntry.Position(snapshot: snapshot, section: ".abstract-block", ratio: 0.4, at: 4)
    #expect(try await storage.savePosition(point, for: paper.id))
    #expect(try await storage.savePosition(older, for: paper.id) == false)
    #expect(try await storage.snapshot().entries[paper.id]?.position == point)
    try await storage.clearHistory()
    #expect(try await storage.savePosition(point, for: paper.id) == false)
    #expect(try await storage.snapshot().entries[paper.id]?.position == nil)
}
