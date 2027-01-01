import Foundation

private struct WebMath: Decodable {
    struct Span: Decodable {
        let index, end: Int
        let literal, latex: String
        let display: Bool
    }
    let text: String?
    let spans: [Span]?
    let fields, total: Int?
}

extension Exchange {
    /// Check selectable text using the real reader adapters. Simulated
    /// attachment choices are independent of the macOS raster study.
    static func testMath() throws {
        let decoder = JSONDecoder()
        var fields = 0, total = 0
        var complete = false
        defer {
            if !complete {
                print("Math verification failed after \(fields) candidate fields and \(total) formulas.")
            }
        }
        while let line = readLine() {
            let input = try decoder.decode(WebMath.self, from: Data(line.utf8))
            guard let text = input.text, let spans = input.spans else {
                guard input.text == nil, input.spans == nil,
                      input.fields == fields, input.total == total, total > 0,
                      readLine() == nil else { throw CatalogError.integrity }
                complete = true
                print("Verified Web and Swift ranges, source copies and reflow for \(total) formulas in \(fields) candidate fields.")
                return
            }
            let math = try MathText(text)
            guard input.fields == nil, input.total == nil,
                  math.formulas.count == spans.count else { throw CatalogError.integrity }
            let all = math.attachmentCandidates(limit: spans.count, preserving: [])
            let projection = math.projection(attachments: all)
            for (i, web) in spans.enumerated() {
                let native = math.formulas[i], range = native.range
                guard range.location == web.index, range.upperBound == web.end,
                      native.display == web.display,
                      native.latex.utf8.elementsEqual(web.latex.utf8),
                      native.literal.utf8.elementsEqual(web.literal.utf8),
                      let glyph = projection.visibleRange(range), glyph.length == 1,
                      projection.originalRange(glyph) == range,
                      projection.quote(glyph)?.utf8.elementsEqual(web.literal.utf8) == true,
                      range.length > 2 else { throw CatalogError.integrity }

                // A smaller font could now fit every expression. A selection
                // strictly inside one of them must keep its exact bytes.
                let inner = NSRange(location: range.location + 1, length: range.length - 2)
                let candidates = math.attachmentCandidates(limit: spans.count, preserving: [inner])
                let resized = math.projection(attachments: candidates)
                guard candidates.count + 1 == spans.count, !candidates.contains(i),
                      let expected = MathText.excerpt(inner, in: text),
                      let selection = resized.visibleRange(inner),
                      resized.originalRange(selection) == inner,
                      resized.quote(selection)?.utf8.elementsEqual(expected.utf8) == true
                else { throw CatalogError.integrity }
            }
            total += spans.count
            fields += 1
        }
        throw CatalogError.integrity // EOF without the producer's final counts
    }
}
