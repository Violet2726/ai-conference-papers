import Foundation
import Testing
@testable import PapersCore

@Test func bibliographyPreservesIdentifiersTypographyAndPublicationEvidence() async throws {
    let db = try Catalog(url: bundled)
    let paper = try await db.paper(id: "acl-2023-short.133")
    #expect(paper.citationKey == "p61636c2d323032332d73686f72742e313333")
    #expect(paper.citationLink == "https://doi.org/10.18653/v1/2023.acl-short.133")
    let unresolved = try await db.paper(id: "kdd-2023-3580305.3599331")
    #expect(unresolved.evidence?.doi_unresolved_on != nil)
    #expect(unresolved.citationLink == unresolved.url)
    #expect(!unresolved.citation.contains("doi.org"))
    let question = try await db.paper(id: "cvpr-2026-Jin_Which_Concepts_to_Forget_and_How_to_Refuse_Decomposing_Concepts_CVPR_2026_paper")
    #expect(!question.citation.contains("?."))
    let ids = [paper.id, "neurips-2026-kLdvyyeVCk", "iclr-2024-pszewhybU9", paper.id]
    let bib = String(decoding: try await CitationFormat.bibtex.bibliography(ids, in: db), as: UTF8.self)
    #expect(bib.components(separatedBy: "@inproceedings{").count == 4)
    #expect(bib.contains(#"Tight\textasciitilde{}\$L\_\textbackslash{}infty\$"#))
    #expect(bib.contains("\\#InsTag"))
    let ris = String(decoding: try await CitationFormat.ris.bibliography(ids, in: db), as: UTF8.self)
    #expect(ris.hasPrefix("TY  - CONF\r\nID  - " + paper.citationKey + "\r\n"))
    #expect(ris.components(separatedBy: "ER  - \r\n\r\n").count == 4)
    let csl = try await CitationFormat.csl.bibliography(ids, in: db)
    let records = try #require(JSONSerialization.jsonObject(with: csl) as? [[String: Any]])
    #expect(records.count == 3)
    #expect(records[0]["id"] as? String == paper.citationKey)
    #expect((records[0]["author"] as? [[String: String]])?.compactMap { $0["literal"] } == paper.authors)
    #expect(records[0]["abstract"] == nil)
    await #expect(throws: CatalogError.missing) {
        try await CitationFormat.ris.bibliography([paper.id, "not-a-paper"], in: db)
    }
}
