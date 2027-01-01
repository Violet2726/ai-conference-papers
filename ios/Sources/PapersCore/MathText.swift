import Foundation

/// TextKit and the DOM count UTF-16 units. Search offsets are converted
/// from scalars in the original field before projecting them into a view.
public struct MathText: Sendable {
    public struct Formula: Sendable {
        public let range: NSRange
        /// Exact source, including delimiters and any escaped notation.
        public let literal: String
        public let latex: String
        public let display: Bool
    }

    public let source: String
    public let formulas: [Formula]

    // Foundation's Range(NSRange, in:) may round a split UTF-16 pair to an
    // empty string on Darwin. Require two genuine Character boundaries,
    // including for plain text, joined emoji and decomposed accents.
    private static func indices(_ range: NSRange, in text: String, length: Int) -> Range<String.Index>? {
        let units = text.utf16
        guard range.location >= 0, range.location < length, range.length > 0,
              range.length <= length - range.location,
              let first = units.index(units.startIndex, offsetBy: range.location, limitedBy: units.endIndex),
              let last = units.index(first, offsetBy: range.length, limitedBy: units.endIndex),
              let lower = String.Index(first, within: text),
              let upper = String.Index(last, within: text),
              lower < upper else { return nil }
        return lower..<upper
    }

    public static func excerpt(_ range: NSRange, in text: String) -> String? {
        guard let indices = indices(range, in: text, length: text.utf16.count) else { return nil }
        return String(text[indices])
    }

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
        formulas = try rows.compactMap { row -> Formula? in
            guard row.start_utf16 >= next, row.end_utf16 > row.start_utf16,
                  row.end_utf16 <= length, !row.latex.isEmpty else { throw CatalogError.integrity }
            next = row.end_utf16
            let range = NSRange(location: row.start_utf16, length: row.end_utf16 - row.start_utf16)
            guard let indices = Self.indices(range, in: text, length: length) else { return nil }
            return Formula(range: range, literal: String(text[indices]), latex: row.latex, display: row.display)
        }
    }

    /// Allow inspecting a selected subexpression without guessing between
    /// formulas or expanding the selection for copy and excerpt.
    public func formulaIndex(intersecting selection: NSRange) -> Int? {
        let length = source.utf16.count
        guard selection.location >= 0, selection.location < length, selection.length > 0,
              selection.length <= length - selection.location else { return nil }
        var found: Int?
        for (index, formula) in formulas.enumerated() {
            if formula.range.location >= selection.upperBound { break }
            if formula.range.upperBound <= selection.location { continue }
            guard found == nil else { return nil }
            found = index
        }
        return found
    }

    /// Move in the literal text, including expressions that cannot be drawn.
    /// Never wrap, revisit a focused formula or consume the user's selection.
    public func formulaRange(relativeTo focus: NSRange?, forward: Bool) -> NSRange? {
        guard let focus else { return forward ? formulas.first?.range : formulas.last?.range }
        let length = source.utf16.count
        guard focus.location >= 0, focus.location <= length,
              focus.length >= 0, focus.length <= length - focus.location else { return nil }
        return forward
            ? formulas.first { $0.range.location >= focus.upperBound }?.range
            : formulas.last { $0.range.upperBound <= focus.location }?.range
    }

    /// A one-character attachment cannot represent a selection endpoint
    /// inside its source. Keep that expression literal across a reflow,
    /// even when a smaller font would now let the image fit.
    public func attachmentCandidates(limit: Int, preserving selections: [NSRange]) -> IndexSet {
        let count = min(formulas.count, max(0, limit))
        var candidates = IndexSet(integersIn: 0..<count)
        guard count > 0, !selections.isEmpty else { return candidates }
        let length = source.utf16.count
        var endpoints = IndexSet()
        for span in selections {
            guard span.location >= 0, span.location <= length,
                  span.length >= 0, span.length <= length - span.location else { return [] }
            if span.length == 0 { continue }
            endpoints.insert(span.location)
            endpoints.insert(span.upperBound)
        }
        for (index, item) in formulas.prefix(count).enumerated() {
            if endpoints.intersects(integersIn: (item.range.location + 1)..<item.range.upperBound) {
                candidates.remove(index)
            }
        }
        return candidates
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
            guard let raw = originalRange(visible) else { return nil }
            return MathText.excerpt(raw, in: source)
        }

        /// A formula menu must never reinterpret a nearby letter, a partial
        /// selection or a literal replacement character as an attachment.
        public func formulaSource(at visible: NSRange) -> String? {
            guard visible.length == 1, let raw = originalRange(visible), folded.contains(raw) else { return nil }
            return MathText.excerpt(raw, in: source)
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
