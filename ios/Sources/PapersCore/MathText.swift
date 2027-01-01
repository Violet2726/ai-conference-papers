import Foundation

/// TextKit and the DOM count UTF-16 units. Search offsets are converted
/// from scalars in the original field before projecting them into a view.
public struct MathText: Sendable {
    public struct Formula: Sendable {
        public let range: NSRange
        public let latex: String
        public let display: Bool
    }

    public let source: String
    public let formulas: [Formula]

    public init(_ text: String) throws {
        source = text
        guard text.utf8.contains(where: { $0 == 36 || $0 == 92 }), text.utf16.count <= 100_000 else {
            formulas = []
            return
        }
        struct Record: Decodable {
            let start_utf16, end_utf16: Int
            let latex: String
            let display: Bool
        }
        let rows: [Record] = try CatalogEngine().call(.init(op: "math_spans", text: text))
        let length = text.utf16.count
        var next = 0
        formulas = try rows.map { row in
            guard row.start_utf16 >= next, row.end_utf16 > row.start_utf16,
                  row.end_utf16 <= length, !row.latex.isEmpty else { throw CatalogError.integrity }
            next = row.end_utf16
            return Formula(range: NSRange(location: row.start_utf16, length: row.end_utf16 - row.start_utf16),
                           latex: row.latex, display: row.display)
        }
    }

    /// Only successfully rendered expressions collapse into a single
    /// attachment. An unsupported or oversized expression stays selectable.
    public func projection(attachments: IndexSet) -> Projection {
        Projection(source: source, folded: formulas.enumerated().compactMap {
            attachments.contains($0.offset) ? $0.element.range : nil
        })
    }

    public struct Projection: Sendable {
        public let source: String
        private let folded: [NSRange]
        public let length: Int

        fileprivate init(source: String, folded: [NSRange]) {
            self.source = source
            self.folded = folded
            length = source.utf16.count - folded.reduce(0) { $0 + $1.length - 1 }
        }

        private func valid(_ range: NSRange, count: Int) -> Bool {
            range.location >= 0 && range.location <= count && range.length >= 0 && range.length <= count - range.location
        }

        private func expand(_ index: Int) -> Int {
            var shifted = index
            for range in folded {
                if shifted <= range.location { break }
                shifted += range.length - 1
            }
            return shifted
        }

        public func originalRange(_ visible: NSRange) -> NSRange? {
            guard valid(visible, count: length) else { return nil }
            let start = expand(visible.location)
            return NSRange(location: start, length: expand(visible.upperBound) - start)
        }

        public func quote(_ visible: NSRange) -> String? {
            guard visible.length > 0, let raw = originalRange(visible), let range = Range(raw, in: source) else { return nil }
            return String(source[range])
        }

        private func collapse(_ index: Int, upper: Bool) -> Int {
            var shift = 0
            for range in folded {
                if index <= range.location { break }
                if index < range.upperBound { return range.location - shift + (upper ? 1 : 0) }
                shift += range.length - 1
            }
            return index - shift
        }

        /// Highlighting any part of a typeset expression selects one complete
        /// glyph. The underlying search evidence keeps its precise coordinates.
        public func visibleRange(_ raw: NSRange) -> NSRange? {
            guard valid(raw, count: source.utf16.count) else { return nil }
            let start = collapse(raw.location, upper: false)
            return NSRange(location: start, length: collapse(raw.upperBound, upper: raw.length > 0) - start)
        }
    }
}
