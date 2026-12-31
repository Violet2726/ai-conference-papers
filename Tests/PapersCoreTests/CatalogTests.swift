import Foundation
import Testing
@testable import PapersCore

let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
let bundled = root.appending(path: "App/Catalog.sqlite")

private struct Vector: Decodable {
    let query: Query
    let limit: Int?
    let total: Int?
    let ids: [String]?
    let error: String?
    let matches: [[SearchMatch]]?
    let counts: [String: [String: Int]]?
}

@Test(arguments: ["vectors", "real"])
func sdkParity(_ name: String) async throws {
    let fixture = name == "vectors"
    let db = try Catalog(url: fixture ? root.appending(path: ".builds/Fixture.sqlite") : bundled, allowFixture: fixture)
    let data = try Data(contentsOf: root.appending(path: ".builds/\(name).json"))
    let cases = try JSONDecoder().decode([Vector].self, from: data)
    #expect(cases.count >= (fixture ? 290 : 41))
    if !fixture {
        #expect(cases.compactMap(\.counts).count >= 5)
        if cases.contains(where: { $0.limit == 18 }) {
            #expect(cases.filter { $0.limit == 18 }.count >= 500)
        }
    }
    for test in cases {
        let q = test.query
        do {
            let page = try await db.search(q, limit: test.limit ?? 50, explaining: !fixture)
            #expect(test.error == nil, "\(q)")
            #expect(page.total == (test.total ?? test.ids?.count), "\(q)")
            #expect(page.items.map(\.id) == test.ids, "\(q)")
            if let matches = test.matches {
                #expect(page.items.count == matches.count)
                for (paper, expected) in zip(page.items, matches) {
                    let actual = page.evidence[paper.id]?.matches ?? []
                    #expect(actual == expected, "Match offsets for \(paper.id) and \(q)")
                }
            }
            if let counts = test.counts {
                for axis in Facet.allCases {
                    #expect(try await db.counts(for: axis, in: q) == counts[axis.rawValue], "\(q), \(axis)")
                }
            }
        } catch let error as CatalogError {
            let code: String
            switch error {
            case .missing: code = "NOT_FOUND"
            case .ambiguous: code = "AMBIGUOUS_ID"
            case .invalid: code = "INVALID_QUERY"
            case .integrity: throw error
            }
            #expect(code == test.error, "\(q) \(error.localizedDescription)")
        }
    }
}

@Test func releaseIntegrityAndEvidence() async throws {
    let db = try Catalog(url: bundled)
    try await db.verify()
    let pin = try JSONDecoder().decode([String:String].self, from: Data(contentsOf: root.appending(path: "Catalog.json")))
    #expect(db.info.snapshot == pin["snapshot"])
    #expect(db.info.release == pin["release"])
    #expect(db.info.records == 97150)
    #expect(db.info.editions.count == 42)
    #expect(db.info.editions.reduce(0) { $0 + $1.coverage.abstract } == 97036)
    let paper = try await db.paper(id: "acl-2023-short.133")
    #expect(paper.evidence?.source == "acl/2023")
    #expect(paper.abstract != nil)
    #expect(paper.evidence?.abstract?.locator.hasPrefix("https://") == true)
    #expect(throws: CatalogError.integrity) { try Catalog(url: root.appending(path: ".builds/Fixture.sqlite")) }
}

@Test func paginationAfterEviction() async throws {
    let db = try Catalog(url: bundled)
    let q = Query("retrieval")
    let first = try await db.search(q, limit: 20)
    await db.releaseCaches()
    let next = try await db.search(q, offset: 20, limit: 20)
    let all = try await db.search(q, limit: 40)
    #expect(first.items + next.items == all.items)
    #expect(try await db.search(q, offset: all.total).items.isEmpty)
}

extension Catalog {
    fileprivate var loadedIndex: Bool { loaded != nil }
}

@Test func unfilteredIDsUseTheRouteTableBeforeMaterializingTheIndex() async throws {
    let db = try Catalog(url: bundled)
    let id = "acl-2023-short.133"
    for input in [id, "10.18653/v1/2023.acl-short.133", "https://aclanthology.org/2023.acl-short.133.pdf"] {
        let page = try await db.search(Query(input), explaining: true)
        #expect(page.items.first?.id == id)
        #expect(page.total == 1 && page.scope == 97150 && page.abstracts == 97036)
        #expect(page.evidence[id]?.matches.first?.field == "identifier")
        #expect(try await db.search(Query(input), offset: 1).items.isEmpty)
        #expect(await db.loadedIndex == false)
    }
    var limited = Query(id)
    limited.years = [2026]
    #expect(try await db.search(limited).outsideScope)
    #expect(await db.loadedIndex)
}
