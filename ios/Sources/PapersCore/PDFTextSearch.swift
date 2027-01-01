import Foundation

/// The engine matches one page at a time. PDFKit selects the original range,
/// even when a preview elides a hyphen and the following line break.
public struct PDFTextSearch: Sendable {
    public struct Match: Sendable {
        public let range: NSRange
        public let snippet: SearchEvidence.Snippet
    }
    private struct Span: Decodable {
        let start_utf16, end_utf16: Int
        let snippet: SearchEvidence.Snippet
    }

    private let query: String

    public init(_ query: String) {
        self.query = query
    }

    public func matches(in text: String, limit: Int) throws -> [Match] {
        guard limit > 0, !query.isEmpty, !text.isEmpty else { return [] }
        let spans: [Span] = try CatalogEngine().call(
            .init(op: "find_text", text: query, limit: limit, previews: true), body: Data(text.utf8)
        )
        let length = text.utf16.count
        var previous = 0
        return try spans.map { span in
            let lo = span.start_utf16, hi = span.end_utf16
            guard lo >= previous, lo < hi, hi <= length, !span.snippet.hit.isEmpty else {
                throw CatalogError.integrity
            }
            previous = hi
            return Match(range: NSRange(location: lo, length: hi - lo), snippet: span.snippet)
        }
    }
}
