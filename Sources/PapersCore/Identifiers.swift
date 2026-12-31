import Foundation

/// These are exact SDK keys. Do not let URL resolution standardize a pasted path first.
struct Identifier {
    let key: String
    var optional = false

    static func parse(_ text: String) throws -> Self? {
        let invalid = CatalogError.invalid("请检查论文 ID、DOI 或原始链接。")
        let doi = #"^10\.[0-9]{4,9}/[^\s<>\x00-\x1f\x7f-\x9f\ufeff]+$"#
        let arxiv = #"^[0-9]{2}(?:0[1-9]|1[0-2])\.[0-9]{4,5}(?:v[1-9][0-9]*)?$"#
        let forum = #"^[-_A-Za-z0-9]{8,14}$"#
        if let id = text.groups(#"^([A-Za-z][A-Za-z0-9]{1,15})(-[0-9]{4}-)(.*)$"#) {
            guard id[3].matches(#"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$"#) else { throw invalid }
            return Self(key: "id:" + id[1].lowercased() + id[2] + id[3])
        }
        if text.matches(#"^(?:(?i:doi)\s*:|10\.[0-9]{4,})"#) {
            let value = text.replacingOccurrences(of: #"^(?i:doi)\s*:\s*"#, with: "", options: .regularExpression)
            guard value.matches(doi) else { throw invalid }
            return Self(key: "doi:" + value.lowercased())
        }
        if let tagged = text.groups(#"^(?i:(arxiv|openreview)):\s*(.*)$"#) {
            let preprint = tagged[1].lowercased() == "arxiv"
            guard tagged[2].matches(preprint ? arxiv : forum) else { throw invalid }
            return Self(key: (preprint ? "arxiv:" : "or:") + tagged[2])
        }
        if !text.matches(#"^(?i:[a-z]+://|(?:dx\.)?doi\.org/|openreview\.net/|arxiv\.org/)"#) {
            return text.matches(forum) ? Self(key: "or:" + text, optional: true) : nil
        }
        let link = text.contains("://") ? text : "https://" + text
        guard let m = link.groups(#"^(?i:https?://([a-z0-9.-]+))(/[^?#]*)(?:\?([^#]+))?$"#),
              !link.matches(#"%(?![a-fA-F0-9]{2})"#), var path = m[2].removingPercentEncoding,
              !path.matches(#"[\s\\\x00-\x1f\x7f-\x9f\ufeff]"#),
              !path.split(separator: "/").contains(where: { $0 == "." || $0 == ".." }) else { throw invalid }
        let host = m[1].lowercased(), query = m[3]
        if host == "openreview.net" {
            guard path == "/forum" || path == "/pdf", query.hasPrefix("id="),
                  let code = String(query.dropFirst(3)).removingPercentEncoding, code.matches(forum) else { throw invalid }
            return Self(key: "or:" + code)
        }
        guard query.isEmpty else { throw invalid }
        if ["doi.org", "dx.doi.org"].contains(host) {
            let value = String(path.dropFirst())
            guard value.matches(doi) else { throw invalid }
            return Self(key: "doi:" + value.lowercased())
        }
        if host == "arxiv.org" {
            guard let parts = path.groups(#"^/(abs|pdf)/([^/]+)/?$"#) else { throw invalid }
            var value = parts[2]
            if parts[1] == "pdf", value.hasSuffix(".pdf") { value.removeLast(4) }
            guard value.matches(arxiv) else { throw invalid }
            return Self(key: "arxiv:" + value)
        }
        if host == "dblp.org", path.hasPrefix("/rec/"), path.hasSuffix(".html") { path.removeLast(5) }
        while path.hasSuffix("/") { path.removeLast() }
        guard host.count <= 253, !path.isEmpty,
              host.matches(#"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$"#) else {
            throw invalid
        }
        return Self(key: "url:" + host + path)
    }
}
