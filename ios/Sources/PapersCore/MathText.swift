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

    public struct Prose: Sendable {
        public enum Style: String, Decodable, Sendable {
            case emph, textbf, textit, texttt, textsf, textrm, textsc, text, mbox, underline
        }

        public struct Piece: Sendable {
            public let range: NSRange
            public let styles: [Style]
        }

        public let range: NSRange
        public let pieces: [Piece]
    }

    public let source: String
    public let formulas: [Formula]
    public let prose: [Prose]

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
            prose = []
            return
        }
        struct Record: Decodable {
            let start_utf16, end_utf16: Int
            let latex: String
            let display: Bool
        }
        struct Part: Decodable {
            let start_utf16, end_utf16: Int
            let styles: [Prose.Style]
        }
        struct Group: Decodable {
            let start_utf16, end_utf16: Int
            let pieces: [Part]
        }
        struct Reading: Decodable {
            let formulas: [Record]
            let prose: [Group]
        }
        let reading: Reading = try CatalogEngine().call(.init(op: "reading_spans", text: text))
        let length = text.utf16.count
        var next = 0
        formulas = try reading.formulas.compactMap { row -> Formula? in
            guard row.start_utf16 >= next, row.end_utf16 > row.start_utf16,
                  row.end_utf16 <= length, !row.latex.isEmpty else { throw CatalogError.integrity }
            next = row.end_utf16
            let range = NSRange(location: row.start_utf16, length: row.end_utf16 - row.start_utf16)
            guard let indices = Self.indices(range, in: text, length: length) else { return nil }
            return Formula(range: range, literal: String(text[indices]), latex: row.latex, display: row.display)
        }
        next = 0
        let expressions = formulas
        var formula = 0
        prose = try reading.prose.compactMap { group -> Prose? in
            guard group.start_utf16 >= next, group.end_utf16 > group.start_utf16,
                  group.end_utf16 <= length, !group.pieces.isEmpty else { throw CatalogError.integrity }
            next = group.end_utf16
            while formula < expressions.count && expressions[formula].range.upperBound <= group.start_utf16 {
                formula += 1
            }
            guard formula == expressions.count || expressions[formula].range.location >= next
            else { throw CatalogError.integrity }
            let range = NSRange(location: group.start_utf16, length: next - group.start_utf16)
            guard Self.indices(range, in: text, length: length) != nil else { return nil }
            var cursor = group.start_utf16
            var pieces: [Prose.Piece] = []
            for part in group.pieces {
                guard part.start_utf16 >= cursor, part.end_utf16 > part.start_utf16,
                      part.end_utf16 <= next else { throw CatalogError.integrity }
                let run = NSRange(location: part.start_utf16, length: part.end_utf16 - part.start_utf16)
                guard Self.indices(run, in: text, length: length) != nil else { return nil }
                pieces.append(Prose.Piece(range: run, styles: part.styles))
                cursor = part.end_utf16
            }
            return Prose(range: range, pieces: pieces)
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

    /// Do not hide the very syntax the user matched or selected. A partial
    /// selection made in flowing prose stays in that view across a reflow.
    public func proseCandidates(preserving selections: [NSRange], matches: [NSRange],
                                previous: Projection? = nil) -> IndexSet {
        let length = source.utf16.count
        guard (selections + matches).allSatisfy({ Projection.valid($0, count: length) }) else { return [] }
        let alreadyVisible = previous?.source.utf8.elementsEqual(source.utf8) == true
            ? previous?.styled ?? [] : []
        var chosen = IndexSet()
        for (index, group) in prose.enumerated() {
            func readable(_ range: NSRange) -> Bool {
                guard range.length > 0, range.location < group.range.upperBound,
                      range.upperBound > group.range.location else { return true }
                return group.pieces.contains {
                    range.location >= $0.range.location && range.upperBound <= $0.range.upperBound
                }
            }
            guard matches.allSatisfy(readable) else { continue }
            if alreadyVisible.contains(index) || selections.allSatisfy({
                ($0.location <= group.range.location && $0.upperBound >= group.range.upperBound) || readable($0)
            }) { chosen.insert(index) }
        }
        return chosen
    }

    /// Attachments replace a whole expression with one glyph. Prose only
    /// folds away markup, retaining selectable characters at their real width.
    public func projection(attachments: IndexSet, prose styled: IndexSet = []) -> Projection {
        Projection(document: self, attachments: attachments, styled: styled)
    }

    public struct Projection: Sendable {
        private struct Fold: Sendable {
            let range: NSRange
            let group: NSRange?
            var width: Int { group == nil ? 1 : 0 }
            var hidden: Int { range.length - width }
        }

        public let source: String
        fileprivate let styled: IndexSet
        private let folded: [Fold]
        public let length: Int

        fileprivate init(document: MathText, attachments: IndexSet, styled: IndexSet) {
            source = document.source
            self.styled = styled
            var edits: [Fold] = []
            for (i, item) in document.formulas.enumerated() where attachments.contains(i) {
                edits.append(Fold(range: item.range, group: nil))
            }
            for (i, item) in document.prose.enumerated() where styled.contains(i) {
                var cursor = item.range.location
                func omit(to end: Int) {
                    guard cursor < end else { return }
                    edits.append(Fold(range: NSRange(location: cursor, length: end - cursor), group: item.range))
                }
                for part in item.pieces {
                    omit(to: part.range.location)
                    cursor = part.range.upperBound
                }
                omit(to: item.range.upperBound)
            }
            folded = edits.sorted { $0.range.location < $1.range.location }
            length = source.utf16.count - folded.reduce(0) { $0 + $1.hidden }
        }

        fileprivate static func valid(_ range: NSRange, count: Int) -> Bool {
            range.location >= 0 && range.location <= count && range.length >= 0 && range.length <= count - range.location
        }

        /// At a hidden boundary, start with the first selected character
        /// and stop just after the last one. Include the outer delimiters
        /// only when the selection contains the entire visible group.
        private func expand(_ index: Int, upper: Bool) -> Int {
            var shifted = index
            for fold in folded {
                if shifted < fold.range.location || (shifted == fold.range.location && (upper || fold.width == 1)) { break }
                shifted += fold.hidden
            }
            return shifted
        }

        public func originalRange(_ visible: NSRange) -> NSRange? {
            guard Self.valid(visible, count: length) else { return nil }
            var start = expand(visible.location, upper: false)
            if visible.length == 0 { return NSRange(location: start, length: 0) }
            var end = expand(visible.upperBound, upper: true)
            var first: NSRange?, last: NSRange?
            for fold in folded {
                if fold.range.location > end { break }
                guard let group = fold.group else { continue }
                if fold.range.upperBound == start && fold.range.location == group.location { first = group }
                if fold.range.location == end && fold.range.upperBound == group.upperBound { last = group }
            }
            if let first, first == last || end >= first.upperBound { start = first.location }
            if let last, start <= last.location { end = last.upperBound }
            return NSRange(location: start, length: end - start)
        }

        public func quote(_ visible: NSRange) -> String? {
            guard let raw = originalRange(visible), raw.length > 0 else { return nil }
            // A partial selection may cross several style runs. Exclude
            // their invisible commands, retaining any complete inner groups.
            var cursor = raw.location
            var output = ""
            for fold in folded {
                if fold.range.location >= raw.upperBound { break }
                guard let group = fold.group, fold.range.location >= cursor,
                      raw.location > group.location || raw.upperBound < group.upperBound else { continue }
                // Adjacent closing and opening commands have no text
                // between them. Check boundaries only for actual text.
                if cursor < fold.range.location {
                    let part = NSRange(location: cursor, length: fold.range.location - cursor)
                    guard let text = MathText.excerpt(part, in: source) else { return nil }
                    output += text
                }
                cursor = fold.range.upperBound
            }
            let tail = NSRange(location: cursor, length: raw.upperBound - cursor)
            guard let text = MathText.excerpt(tail, in: source) else { return nil }
            return output + text
        }

        /// A formula menu must never reinterpret a nearby letter, a partial
        /// selection or a literal replacement character as an attachment.
        public func formulaSource(at visible: NSRange) -> String? {
            guard visible.length == 1, let raw = originalRange(visible),
                  folded.contains(where: { $0.group == nil && $0.range == raw }) else { return nil }
            return MathText.excerpt(raw, in: source)
        }

        private func collapse(_ index: Int, upper: Bool) -> Int {
            var shift = 0
            for fold in folded {
                if index <= fold.range.location { break }
                if index < fold.range.upperBound { return fold.range.location - shift + (upper ? fold.width : 0) }
                shift += fold.hidden
            }
            return index - shift
        }

        public func visibleRange(_ raw: NSRange) -> NSRange? {
            guard Self.valid(raw, count: source.utf16.count) else { return nil }
            let start = collapse(raw.location, upper: false)
            return NSRange(location: start, length: collapse(raw.upperBound, upper: raw.length > 0) - start)
        }
    }
}
