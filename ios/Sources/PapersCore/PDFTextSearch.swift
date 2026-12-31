import Foundation

/// Match a reading copy of the text, then return PDFKit's original UTF-16
/// ranges. The PDF and text copied from its selection are never rewritten.
public struct PDFTextSearch: Sendable {
    private let terms: [String]

    public init(_ query: String) {
        let joined = Line(query, preserveBreakHyphen: false)
        var values = [joined.value.trimmingCharacters(in: .whitespacesAndNewlines)]
        if joined.hadBreakHyphen {
            let kept = Line(query, preserveBreakHyphen: true)
            values.append(kept.value.trimmingCharacters(in: .whitespacesAndNewlines))
        }
        terms = values.filter { !$0.isEmpty }
    }

    public func ranges(in text: String, limit: Int) -> [NSRange] {
        guard !text.isEmpty, limit > 0, !terms.isEmpty else { return [] }
        let page = Line(text, preserveBreakHyphen: false)
        var found = Set<NSRange>()
        func search(_ line: Line, for term: String) {
            let value = line.value as NSString
            var cursor = 0, count = 0
            while cursor < value.length && count < limit {
                let match = value.range(of: term, options: [.caseInsensitive, .diacriticInsensitive, .widthInsensitive],
                                        range: NSRange(location: cursor, length: value.length - cursor))
                guard match.location != NSNotFound, match.length > 0 else { break }
                let low = line.source[match.location]
                let high = line.source[NSMaxRange(match) - 1] + 1
                let raw = NSRange(location: low, length: high - low)
                found.insert((text as NSString).rangeOfComposedCharacterSequences(for: raw))
                cursor = NSMaxRange(match)
                count += 1
            }
        }
        for term in terms { search(page, for: term) }
        if page.hadBreakHyphen && terms.contains(where: { $0.contains("-") }) {
            let kept = Line(text, preserveBreakHyphen: true)
            for term in terms where term.contains("-") { search(kept, for: term) }
        }
        return Array(found.sorted { ($0.location, $0.length) < ($1.location, $1.length) }.prefix(limit))
    }
}

private struct Line {
    let value: String
    let source: [Int]
    let hadBreakHyphen: Bool

    init(_ raw: String, preserveBreakHyphen: Bool) {
        let input = Array(raw.utf16)
        var output = [UInt16]()
        var offsets = [Int]()
        output.reserveCapacity(input.count)
        offsets.reserveCapacity(input.count)
        var i = 0, broken = false
        func write(_ unit: UInt16, at index: Int) {
            offsets.append(index)
            output.append(unit)
        }
        while i < input.count {
            let unit = input[i]
            if Self.space(unit) {
                let start = i
                var hardBreak = false
                repeat {
                    let white = input[i]
                    if white == 10 || white == 13 || white == 0x2028 || white == 0x2029 { hardBreak = true }
                    i += 1
                } while i < input.count && Self.space(input[i])
                if hardBreak, i < input.count {
                    if output.last == 45, output.count > 1,
                       Self.letter(output[output.count - 2]), Self.letter(input[i]) {
                        broken = true
                        if !preserveBreakHyphen { output.removeLast(); offsets.removeLast() }
                        continue
                    }
                    if start > 0 && input[start - 1] == 0x00AD { continue }
                    if let left = output.last, Self.han(left) && Self.han(input[i]) { continue }
                }
                write(32, at: start)
                continue
            }
            switch unit {
            case 0x00AD: break
            case 0x2010, 0x2011: write(45, at: i)
            case 0xFB00...0xFB06:
                let pair = ["ff", "fi", "fl", "ffi", "ffl", "st", "st"][Int(unit - 0xFB00)]
                for letter in pair.utf16 { write(letter, at: i) }
            default: write(unit, at: i)
            }
            i += 1
        }
        value = String(decoding: output, as: UTF16.self)
        source = offsets
        hadBreakHyphen = broken
    }

    private static func space(_ unit: UInt16) -> Bool {
        switch unit {
        case 9...13, 32, 0x85, 0xA0, 0x1680, 0x2000...0x200A, 0x2028, 0x2029, 0x202F, 0x205F, 0x3000: true
        default: false
        }
    }
    private static func letter(_ unit: UInt16) -> Bool {
        Unicode.Scalar(unit)?.properties.isAlphabetic == true
    }
    private static func han(_ unit: UInt16) -> Bool {
        (0x3400...0x9FFF).contains(unit) || (0xF900...0xFAFF).contains(unit)
    }
}
