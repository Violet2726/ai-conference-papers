import Foundation

public extension Paper {
    var citationLink: String? {
        if let doi, !doi.isEmpty, evidence?.doi_unresolved_on == nil { return "https://doi.org/" + doi }
        return url
    }

    var citation: String {
        func sentence(_ phrase: String) -> String {
            guard let last = phrase.last else { return "" }
            return ".?!。？！".contains(last) ? phrase : phrase + "."
        }
        let publication = venue + " " + String(year)
        return [sentence(authors.joined(separator: ", ")), sentence(title),
                sentence(publication), inactive ? "[\(status)]" : "", citationLink ?? ""]
            .filter { !$0.isEmpty }.joined(separator: " ")
    }

    /// Lossless UTF-8 ID key shared with the Web exporter, even for case-sensitive IDs.
    var citationKey: String { "p" + hexadecimal(id.utf8) }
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
    @concurrent
    public func bibliography(_ ids: [String], in catalog: Catalog) async throws -> Data {
        guard !ids.isEmpty else { throw CatalogError.missing }
        var output = Data()
        var seen = Set<String>()
        if self == .csl { output.append(91) }
        for id in ids where seen.insert(id).inserted {
            try Task.checkCancellation()
            let paper = try await catalog.paper(id: id)
            if self == .csl && seen.count > 1 { output.append(44) }
            output.append(try reference(paper))
        }
        if self == .csl { output.append(contentsOf: "]\n".utf8) }
        return output
    }

    private func reference(_ p: Paper) throws -> Data {
        guard let url = p.url, p.evidence != nil else { throw CatalogError.missing }
        let key = p.citationKey
        let note = p.inactive ? p.status : ""
        switch self {
        case .bibtex:
            let authors = p.authors.map { "{" + tex($0) + "}" }.joined(separator: " and ")
            let fields = [
                ("title", "{" + tex(p.title) + "}"), ("author", authors),
                ("booktitle", tex(p.venue)), ("year", String(p.year)),
                ("doi", tex(p.doi ?? "")), ("url", tex(url)), ("note", note)
            ]
            let contents = fields.filter { !$0.1.isEmpty }.map { "  \($0.0) = {\($0.1)}" }.joined(separator: ",\n")
            return Data("@inproceedings{\(key),\n\(contents)\n}\n\n".utf8)
        case .ris:
            var fields = [("TY", "CONF"), ("ID", key), ("TI", p.title)]
            fields.append(contentsOf: p.authors.map { ("AU", $0) })
            fields += [("T2", p.venue), ("PY", String(p.year)), ("DO", p.doi ?? ""), ("UR", url), ("N1", note)]
            var result = ""
            for (name, value) in fields where !value.isEmpty {
                let line = value.replacingOccurrences(of: #"[\r\n]+"#, with: " ", options: .regularExpression)
                result += name + "  - " + line + "\r\n"
            }
            return Data((result + "ER  - \r\n\r\n").utf8)
        case .csl:
            var record: [String: Any] = [
                "id": key, "type": "paper-conference", "title": p.title,
                "author": p.authors.map { ["literal": $0] }, "container-title": p.venue,
                "issued": ["date-parts": [[p.year]]], "URL": url
            ]
            if let doi = p.doi, !doi.isEmpty { record["DOI"] = doi }
            if !note.isEmpty { record["note"] = note }
            return try JSONSerialization.data(withJSONObject: record, options: [.sortedKeys, .withoutEscapingSlashes])
        }
    }

    private func tex(_ text: String) -> String {
        var value = ""
        for scalar in text.unicodeScalars {
            switch scalar {
            case "\\": value += "\\textbackslash{}"
            case "~": value += "\\textasciitilde{}"
            case "^": value += "\\textasciicircum{}"
            case "{", "}", "&", "%", "#", "_", "$":
                value += "\\"
                value.unicodeScalars.append(scalar)
            default: value.unicodeScalars.append(scalar)
            }
        }
        return value
    }
}
