import Foundation
import Testing
@testable import PapersCore

@Test func selectionsPreserveFileOrderAndDistinguishOutsideFromMissing() async throws {
    let catalog = try testCatalog()
    var query = Query("retrieval")
    query.venues = ["acl"]
    query.years = [2023]
    let original = try await catalog.search(query, limit: 15)
    #expect(original.total > 15)
    let ids = [original.items[14].id, original.items[0].id, "acl-2023-short.133"]
    let data = try await catalog.exportReview(query, ids: [ids[0], ids[1], "ACL-2023-short.133"])
    let file = try Review.read(data)
    #expect(file.ids == ids)
    let report = try await catalog.review(file)
    #expect(report.total == original.total)
    #expect(report.matched == ids)
    let selection = try await catalog.selection(in: report, offset: 1, limit: 1)
    #expect(selection.total == 3)
    #expect(selection.items.map(\.id) == [ids[1]])
    #expect(selection.evidence[ids[1]]?.matches.isEmpty == false)
    let outside = "aaai-2023-25070", missing = "acl-2023-absent"
    let noisy = ids + [outside, missing, outside, "ACL-2023-short.133", "ACL-2023-absent"]
    let checked = try await catalog.review(Review(snapshot: file.snapshot, query: query, ids: noisy))
    #expect(checked.matched == ids)
    #expect(checked.duplicate == [outside, ids[2], missing])
    #expect(checked.outside == [outside])
    #expect(checked.missing == [missing])
    await #expect(throws: Review.Problem.selection) { try await catalog.exportReview(query, ids: noisy) }
    await #expect(throws: Review.Problem.snapshot) {
        try await catalog.review(Review(snapshot: String(repeating: "f", count: 64), query: query))
    }
}

@Test func publicSearchLinksUseUTF8AndRoundTripEscapedCriteria() throws {
    let pin = String(repeating: "a", count: 64)
    var q = Query("title:\"C++ & R&D\" OR 剪枝")
    q.venues = ["acl", "cvpr"]
    q.editions = ["acl/2023"]
    q.years = [2023, 2025]
    q.topics = ["AI/ML (3)", "T+1"]
    q.tracks = ["Oral"]
    q.presentations = ["A = B"]
    q.author = "O'Neill"
    q.sort = .oldest
    q.expand = true
    q.with_abstract = true
    q.explore = true
    q.include_inactive = true
    let url = try SearchLink.url(for: q, snapshot: pin, paper: "acl-2023-short.133")
    #expect(url.absoluteString.contains("C%2B%2B+%26+R%26D"))
    let result = try SearchLink(url.absoluteString)
    #expect(result.query == q)
    #expect(result.snapshot == pin)
    #expect(result.paper == "acl-2023-short.133")
    #expect(try SearchLink("/#/search?paper=ICLR-2025-AaBbc").paper == "iclr-2025-AaBbc")
    #expect(throws: Review.Problem.link) { try SearchLink("/#/search?paper=invalid") }
    for value in ["https://example.com/#/search?q=a", "/#/search?author=%zz", "/#/search?q=q&q=b",
                  "/#/search?expand=yes", "/#/search?author=b&secret=1", "/#/search?year=3", "/#/search?s=short"] {
        #expect(throws: (any Error).self) { try SearchLink(value) }
    }
}

@Test func rejectPrivateOrMalformedReviewFiles() throws {
    let pin = String(repeating: "b", count: 64)
    let data = try Review(snapshot: pin, query: Query("图模型")).data()
    let valid = try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
    #expect(valid["reason"] == nil)
    #expect(valid["ids"] == nil)
    #expect(try Review.read(data).query == Query("图模型"))
    let mutations: [[String: Any]] = [["kind": "library"], ["secret": "unexpected"], ["query": ["q": NSNull()]],
                                      ["query": ["note": "private"]], ["contract": 4], ["ids": []], ["selection": "selected"],
                                      ["reason": String(repeating: "a", count: 513)], ["created_at": "yesterday"]]
    for mutation in mutations {
        let changed = try JSONSerialization.data(withJSONObject: valid.merging(mutation) { _, value in value })
        #expect(throws: Review.Problem.file) { try Review.read(changed) }
    }
    #expect(throws: Review.Problem.size) { try Review.read(Data(repeating: 10, count: Review.byteLimit + 1)) }
}

@Test func sdkFileAndWebLinkResolveTheSamePublicSearch() async throws {
    struct Selection: Decodable { let ids: [String]; let link: String; let total: Int }
    let folder = root.appending(path: ".builds")
    let selection = try JSONDecoder().decode(Selection.self, from: Data(contentsOf: folder.appending(path: "sdk-link.json")))
    let file = try Review.read(Data(contentsOf: folder.appending(path: "sdk.review.json")))
    let db = try testCatalog()
    let report = try await db.review(file)
    #expect(report.total == selection.total)
    #expect(report.matched == selection.ids)
    #expect(file.reason == "独立复核")
    #expect(try await db.selection(in: report).items.map(\.id) == selection.ids)
    let link = try SearchLink(selection.link)
    #expect(link.snapshot == file.snapshot)
    #expect(link.paper == selection.ids.first)
    #expect(link.query == file.query)
    let shared = try SearchLink.url(for: file.query, snapshot: file.snapshot, paper: selection.ids.first)
    #expect(shared.absoluteString == selection.link)
    let fresh = try Review.read(await db.exportReview(file.query, ids: report.matched))
    #expect(fresh.reason == nil)
    #expect(fresh.ids == file.ids)
}
