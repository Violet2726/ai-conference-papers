import Foundation
import Testing
@testable import PapersCore

let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
let source = root.appending(path: "../paperdata/release")

final class TemporaryCatalog: Sendable {
    let url = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    deinit { try? FileManager.default.removeItem(at: url) }
}

func testCatalog(source data: URL = source, allowFixture: Bool = false) throws -> Catalog {
    let cache = TemporaryCatalog()
    let transport = CatalogTransport(site: false) { [cache] path, _, _, _ in
        _ = cache
        let tail = path.split(separator: "/").dropFirst(2).joined(separator: "/")
        return try Data(contentsOf: data.appending(path: tail))
    }
    let manifest = try CatalogManifest(Data(contentsOf: data.appending(path: "manifest.json")),
                                       allowFixture: allowFixture)
    return try Catalog(directory: cache.url, manifest: manifest, transport: transport)
}

private struct Vector: Decodable {
    let query: Query
    let limit: Int?
    let total: Int?
    let ids: [String]?
    let error: String?
    let matches: [[SearchMatch]]?
    let terms, unmatched: [String]?
    let expansions: [String: String]?
    let counts: [String: [String: Int]]?
}

@Test(arguments: ["vectors", "real"])
func sdkParity(_ name: String) async throws {
    let fixture = name == "vectors"
    let db = try testCatalog(source: fixture ? root.appending(path: ".builds/Fixture") : source, allowFixture: fixture)
    let path = fixture ? "../contracts/catalog/vectors.json" : ".builds/real.json"
    let data = try Data(contentsOf: root.appending(path: path))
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
            if !fixture {
                #expect(page.terms == test.terms, "\(q)")
                #expect(page.unmatched == test.unmatched, "\(q)")
                #expect(page.expansions == test.expansions, "\(q)")
            }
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

// The website and the candidate in paperdata/ can advance independently.
// Exercise the exact transport and manifest policy used by a clean installation.
@Test func bundledCatalog() async throws {
    let cache = TemporaryCatalog()
    defer { withExtendedLifetime(cache) {} }
    let file = root.appending(path: "App/CatalogSeed.json")
    let db = try Catalog(directory: cache.url, seed: file)
    #expect(!db.info.synthetic)
    #expect(db.info.records > 0)
    guard ProcessInfo.processInfo.environment["ACP_CHECK_PUBLIC_CATALOG"] == "true" else { return }
    let pin = try await db.publication(false)
    try #require(pin.snapshot == db.info.snapshot && pin.release == db.info.release,
                 "The installed seed must address the public catalog at first launch.")
    let published = try await CatalogTransport.web.read("snapshots/" + pin.snapshot + "/manifest.json", 2 << 20, false)
    let bundled = try Data(contentsOf: file)
    #expect(published == bundled)
    print("Verified public startup catalog \(pin.release), \(pin.snapshot) against the device seed.")
}

@Test func releaseIntegrityAndEvidence() async throws {
    let db = try testCatalog()
    try await db.verify()
    let pin = try JSONDecoder().decode([String:String].self, from: Data(contentsOf: root.appending(path: "../paperdata/pin.json")))
    #expect(db.info.snapshot == pin["snapshot"])
    #expect(db.info.release == pin["release"])
    struct Coverage: Decodable { let papers, abstracts: Int }
    let observed = try JSONDecoder().decode([String: Coverage].self,
        from: Data(contentsOf: root.appending(path: ".builds/coverage.json")))
    #expect(Set(db.info.editions.map(\.key)) == Set(observed.keys))
    #expect(db.info.records == observed.values.reduce(0) { $0 + $1.papers })
    for edition in db.info.editions {
        let coverage = try #require(observed[edition.key])
        #expect(edition.records == coverage.papers)
        #expect(edition.coverage.abstract == coverage.abstracts)
    }
    let paper = try await db.paper(id: "acl-2023-short.133")
    #expect(paper.evidence?.source == "acl/2023")
    #expect(paper.abstract != nil)
    #expect(paper.evidence?.abstract?.locator.hasPrefix("https://") == true)
    #expect(throws: CatalogError.integrity) { try testCatalog(source: root.appending(path: ".builds/Fixture")) }
}

@Test func paginationAfterEviction() async throws {
    let db = try testCatalog()
    let q = Query("retrieval")
    let first = try await db.search(q, limit: 20)
    await db.releaseCaches()
    let next = try await db.search(q, offset: 20, limit: 20)
    let all = try await db.search(q, limit: 40)
    #expect(first.items + next.items == all.items)
    #expect(try await db.search(q, offset: all.total).items.isEmpty)
}

extension Catalog {
    fileprivate func containsRoot(_ name: String) throws -> Bool {
        struct Roots: Decodable { let files: [CatalogBlock] }
        let files = try JSONDecoder().decode(Roots.self, from: manifest.data).files
        return try files.contains { try $0.role == name && disk.has($0) }
    }
}

@Test func identifierSearchDoesNotDownloadPostingsOrLexicon() async throws {
    let db = try testCatalog()
    let id = "acl-2023-short.133"
    for input in [id, "10.18653/v1/2023.acl-short.133", "https://aclanthology.org/2023.acl-short.133.pdf"] {
        let page = try await db.search(Query(input), explaining: true)
        #expect(page.items.first?.id == id)
        #expect(page.total == 1 && page.scope == db.info.records)
        #expect(page.abstracts == db.info.editions.reduce(0) { $0 + $1.coverage.abstract })
        #expect(page.evidence[id]?.matches.first?.field == "identifier")
        #expect(try await db.search(Query(input), offset: 1).items.isEmpty)
        #expect(try await db.containsRoot("postings") == false)
        #expect(try await db.containsRoot("lexicon") == false)
    }
    var limited = Query(id)
    limited.years = [2026]
    #expect(try await db.search(limited).outsideScope)
    #expect(try await db.containsRoot("facets"))
}
@Test func forumCommentsKeepThePaperIdentityOutOfTheKeywordIndex() async throws {
    let db = try testCatalog()
    let forum = "https://openreview.net/forum?id=02f3mUtqnM"
    let query = Query(forum + "&noteId=abcdefghi&referrer=%5BAuthor%20Console%5D")
    let page = try await db.search(query, explaining: true)
    #expect(page.total == 1)
    #expect(page.items.first?.id == "iclr-2024-02f3mUtqnM")
    #expect(page.query.q == forum)
    #expect(try await db.containsRoot("postings") == false)
    #expect(try await db.containsRoot("lexicon") == false)
}

@Test func scientificNamesAreResolvedOnlyOnEntryAndReplayedVerbatim() async throws {
    let db = try testCatalog()
    for (typed, title, id) in [
        ("K²VAE", "$K^2$VAE", "icml-2025-71Mm8GDGYd"),
        ("A₂DEPT", "$A_2$DEPT", "icml-2026-IymM8s8Dme"),
        ("P2C2Net", "P$^2$C$^2$Net", "neurips-2024-motImXq3B1"),
        ("3DGS2-TR", "3DGS$^2$-TR", "icml-2026-Kaliw0BQL9")
    ] {
        let raw = Query(typed)
        let page = try await db.search(raw, explaining: true, input: .text)
        #expect(page.items.map(\.id) == [id])
        #expect(page.query.q == "title:\"\(title)\"")
        #expect(page.evidence[id]?.matches.first?.field == "title")
        let replay = try await db.search(page.query, explaining: true)
        #expect(page.evidence == replay.evidence && replay.items == page.items)
        #expect(try await db.search(raw).total == 0)
    }
    let title = try await db.paper(id: "acl-2023-short.133").title
    let pasted = try await db.search(Query(title), input: .paste)
    #expect(pasted.query.q.hasPrefix("title:\""))
    var scoped = Query("K2VAE")
    scoped.editions = ["icml/2024"]
    #expect(try await db.search(scoped, input: .text).total == 0)
    #expect(try await db.search(Query("K₂VAE"), input: .text).total == 0)
}
