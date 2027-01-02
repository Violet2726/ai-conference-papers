import Testing
@testable import PapersCore

@Test func findAuthorsOnDeviceInPublicationOrder() throws {
    let names = ["David Liu", "Afonso Simplício", "Li Li", "Li Li", "David Adelani", "Lili", "Cecilia Liu"]
    #expect(try SearchEvidence.authorIndices(names, matching: "David David") == [])
    #expect(try SearchEvidence.authorIndices(names, matching: "Li Li") == [2, 3])
    #expect(try SearchEvidence.authorIndices(names, matching: "simplicio, Afo") == [1])
    #expect(try SearchEvidence.authorIndices(names, matching: "adelani David") == [4])
    #expect(try SearchEvidence.authorIndices(names, matching: "") == Array(names.indices))
}

@Test func separateBylineCreditsRetainTheirOriginalEvidence() {
    func hit(_ index: Int?, _ word: String, start: Int = 0, field: String = "author") -> SearchMatch {
        SearchMatch(field: field, term: word, expanded: false, start: start,
                    end: start + word.unicodeScalars.count, text: word, author_index: index)
    }
    let surname = hit(2, "Li", start: 3)
    let given = hit(2, "𠮷田")
    let earlier = hit(0, "Li", start: 3)
    let title = hit(nil, "learning", field: "title")
    let topic = hit(nil, "learning", field: "topic")
    let invalid = hit(3, "unattributed")
    let identifier = hit(nil, "id", field: "identifier")
    let records = [identifier, title, surname, topic, earlier, given, invalid, topic]
    #expect(SearchEvidence.rows(records, authors: ["𠮷田 Li", "Ada", "𠮷田 Li"]) == [
        .field(title), .author(index: 0, hits: [earlier]), .author(index: 2, hits: [surname, given]),
        .field(topic), .field(invalid), .field(topic)
    ])
}

@Test func catalogAuthorQueryExplainsBothWordsOnTheSameCredit() async throws {
    let db = try testCatalog()
    var query = Query()
    query.author = "Weizhe Lin"
    query.sort = .year
    let page = try await db.search(query, explaining: true)
    let paper = try #require(page.items.first { $0.id == "acl-2026-long.1895" })
    let matches = try #require(page.evidence[paper.id]?.matches)
    #expect(matches.map(\.text) == ["Weizhe", "Lin"])
    #expect(matches.map(\.start) == [0, 7])
    #expect(SearchEvidence.rows(matches, authors: paper.authors) == [.author(index: 3, hits: matches)])
}
