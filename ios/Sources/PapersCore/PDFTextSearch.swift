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
        let omit_utf16: [[Int]]?
    }

    private let query: String

    public init(_ query: String) {
        self.query = query
    }

    public func matches(in text: String, limit: Int) throws -> [Match] {
        guard limit > 0, !query.isEmpty, !text.isEmpty else { return [] }
        let spans: [Span] = try CatalogEngine().call(
            .init(op: "find_text", text: query, limit: limit), body: Data(text.utf8)
        )
        let page = text as NSString
        var matches = [Match]()
        for span in spans {
            let lo = span.start_utf16, hi = span.end_utf16
            guard lo >= 0, lo < hi, hi <= page.length else { throw CatalogError.integrity }
            let range = page.rangeOfComposedCharacterSequences(for: NSRange(location: lo, length: hi - lo))
            if let previous = matches.last, NSMaxRange(previous.range) > range.location { continue }
            var hit = "", cursor = range.location
            for gap in span.omit_utf16 ?? [] {
                guard gap.count == 2, cursor <= gap[0], gap[0] < gap[1], gap[1] <= hi else {
                    throw CatalogError.integrity
                }
                hit += page.substring(with: NSRange(location: cursor, length: gap[0] - cursor))
                cursor = gap[1]
            }
            hit += page.substring(with: NSRange(location: cursor, length: NSMaxRange(range) - cursor))
            matches.append(Match(range: range, snippet: Self.snippet(page, range, hit)))
        }
        return matches
    }

    /// Keep the original spelling outside the hit. A line break alone
    /// cannot tell us whether a neighbouring compound uses a hyphen.
    private static func snippet(_ page: NSString, _ range: NSRange, _ hit: String) -> SearchEvidence.Snippet {
        func inline(_ part: String) -> String {
            var line = String.UnicodeScalarView()
            var space = false, wrapped = false
            for c in part.unicodeScalars {
                if c.properties.isWhitespace {
                    space = true
                    if c == "\r" || c == "\n" || c == "\u{2028}" || c == "\u{2029}" { wrapped = true }
                } else {
                    if space {
                        let last = line.last
                        if !wrapped || !(last == "-" || last == "‐" || last == "‑") { line.append(" ") }
                        space = false
                        wrapped = false
                    }
                    line.append(c)
                }
            }
            if space { line.append(" ") }
            return String(line)
        }
        let start = max(0, range.location - 42), end = min(page.length, NSMaxRange(range) + 66)
        let context = page.rangeOfComposedCharacterSequences(for: NSRange(location: start, length: end - start))
        let left = NSRange(location: context.location, length: range.location - context.location)
        let right = NSRange(location: NSMaxRange(range), length: NSMaxRange(context) - NSMaxRange(range))
        var before = inline(page.substring(with: left))
        var after = inline(page.substring(with: right))
        if context.location > 0 {
            if let space = before.prefix(18).firstIndex(of: " ") {
                before = String(before[before.index(after: space)...])
            }
            before = "…" + before
        }
        if NSMaxRange(context) < page.length {
            if let space = after.suffix(18).lastIndex(of: " ") {
                after = String(after[..<space])
            }
            after += "…"
        }
        return .init(before: before, hit: inline(hit), after: after)
    }
}
