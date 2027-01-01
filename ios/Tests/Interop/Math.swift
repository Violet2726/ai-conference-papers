import Foundation

private struct WebMath: Decodable {
    struct Span: Decodable {
        let index, end: Int
        let literal, latex: String
        let display: Bool
    }
    struct Group: Decodable {
        struct Piece: Decodable {
            let index, end: Int
            let style: String
        }
        let index, end: Int
        let pieces: [Piece]
    }
    let text: String?
    let spans: [Span]?
    let prose: [Group]?
    let fields, total, styledGroups: Int?
}

extension Exchange {
    /// Check selectable text using the real reader adapters. Simulated
    /// attachment choices are independent of the macOS raster study.
    static func testMath() throws {
        let decoder = JSONDecoder()
        var fields = 0, total = 0, styled = 0
        var complete = false
        defer {
            if !complete {
                print("Math verification failed after \(fields) candidate fields and \(total) formulas.")
            }
        }
        while let line = readLine() {
            let input = try decoder.decode(WebMath.self, from: Data(line.utf8))
            guard let text = input.text, let spans = input.spans, let groups = input.prose else {
                guard input.text == nil, input.spans == nil, input.prose == nil,
                      input.fields == fields, input.total == total, total > 0,
                      input.styledGroups == styled, styled > 0,
                      readLine() == nil else { throw CatalogError.integrity }
                complete = true
                print("Verified Web and Swift ranges, copies and reflow for \(total) formulas and \(styled) text groups in \(fields) fields.")
                return
            }
            let math = try MathText(text)
            guard input.fields == nil, input.total == nil, input.styledGroups == nil,
                  math.formulas.count == spans.count, math.prose.count == groups.count else { throw CatalogError.integrity }
            let all = math.attachmentCandidates(limit: spans.count, preserving: [])
            let running = math.proseCandidates(preserving: [], matches: [])
            let projection = math.projection(attachments: all, prose: running)
            let completeText = NSRange(location: 0, length: projection.length)
            guard projection.quote(completeText)?.utf8.elementsEqual(text.utf8) == true
            else { throw CatalogError.integrity }
            for (web, group) in zip(groups, math.prose) {
                guard web.index == group.range.location, web.end == group.range.upperBound,
                      web.pieces.count == group.pieces.count,
                      let full = projection.visibleRange(group.range),
                      projection.originalRange(full) == group.range else { throw CatalogError.integrity }
                var cursor = full.location
                for (run, piece) in zip(web.pieces, group.pieces) {
                    guard piece.range.location == run.index, piece.range.upperBound == run.end,
                          piece.styles.map(\.rawValue).joined(separator: " ") == run.style,
                          let area = projection.visibleRange(piece.range),
                          area.location == cursor, area.length == piece.range.length,
                          let raw = MathText.excerpt(area == full ? group.range : piece.range, in: text),
                          projection.quote(area)?.utf8.elementsEqual(raw.utf8) == true
                    else { throw CatalogError.integrity }
                    cursor = area.upperBound
                }
                guard cursor == full.upperBound else { throw CatalogError.integrity }
            }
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
                let resized = math.projection(attachments: candidates, prose: running)
                guard candidates.count + 1 == spans.count, !candidates.contains(i),
                      let expected = MathText.excerpt(inner, in: text),
                      let selection = resized.visibleRange(inner),
                      resized.originalRange(selection) == inner,
                      resized.quote(selection)?.utf8.elementsEqual(expected.utf8) == true
                else { throw CatalogError.integrity }
            }
            total += spans.count
            styled += groups.count
            fields += 1
        }
        throw CatalogError.integrity // EOF without the producer's final counts
    }
}
