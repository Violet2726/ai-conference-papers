import Foundation

public extension Paper {
    var citationLink: String? {
        if let doi, !doi.isEmpty, evidence?.doi_unresolved_on == nil { return "https://doi.org/" + doi }
        return url
    }

    var citation: String {
        get throws {
            guard url != nil, evidence != nil else { throw CatalogError.missing }
            return try CatalogEngine().call(.init(op: "format", format: "plain", start: true, end: true),
                                            body: JSONEncoder().encode([self]))
        }
    }

    var citationKey: String {
        get throws { try CatalogEngine().call(.init(op: "cite_key", text: id)) }
    }
}

public enum CitationFormat: String, CaseIterable, Identifiable, Sendable {
    case bibtex = "BibTeX", ris = "RIS", csl = "CSL JSON"

    public var id: Self { self }
    public var fileExtension: String {
        switch self {
        case .bibtex: "bib"
        case .ris: "ris"
        case .csl: "json"
        }
    }

    /// Take only catalog identifiers. Never include library metadata, private
    /// annotations, document paths or translations in a shared bibliography.
    public func bibliography(_ ids: [String], in catalog: Catalog) async throws -> Data {
        try await catalog.bibliography(ids, format: self)
    }

    fileprivate var wire: String {
        switch self {
        case .bibtex: "bibtex"
        case .ris: "ris"
        case .csl: "csl-json"
        }
    }
}

extension Catalog {
    fileprivate func bibliography(_ ids: [String], format: CitationFormat) async throws -> Data {
        try await beginRead()
        defer { endRead() }
        var seen = Set<String>()
        let unique = ids.filter { seen.insert($0).inserted }
        guard !unique.isEmpty, unique.allSatisfy(isPaperID) else { throw CatalogError.missing }
        var result = Data()
        for start in stride(from: 0, to: unique.count, by: 64) {
            let end = min(start + 64, unique.count)
            let items = try await papers(Array(unique[start..<end]))
            let text: String = try engine.call(.init(op: "format", offset: start, format: format.wire,
                                                             start: start == 0, end: end == unique.count),
                                                      body: JSONEncoder().encode(items))
            result.append(contentsOf: text.utf8)
        }
        return result
    }
}
