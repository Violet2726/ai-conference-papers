import Foundation

/// A local navigation target. The PDF and its text layer are left untouched.
public struct ReadingSection: Sendable, Equatable {
    public let title: String
    public let level: Int
    public let page: Int
    public let point: PDFPoint?

    public init(title: String, level: Int, page: Int, point: PDFPoint?) {
        self.title = title
        self.level = level
        self.page = page
        self.point = point
    }

    /// Fractions of the crop box, measured from the top left.
    public struct Line: Sendable {
        let text: String
        let bold: Bool
        let size, x, y, width: Double

        public init(text: String, bold: Bool, size: Double, x: Double, y: Double, width: Double) {
            self.text = text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
            self.bold = bold
            self.size = size
            self.x = x
            self.y = y
            self.width = width
        }
    }

    private static let familiar: Set<String> = [
        "abstract", "summary", "introduction", "related work", "background", "method", "methods",
        "experiments", "results", "discussion", "conclusion", "conclusions", "limitations",
        "acknowledgements", "acknowledgments", "ethics statement", "impact statement",
        "references", "bibliography", "appendix", "supplementary material",
        "摘要", "引言", "相关工作", "方法", "实验", "实验结果", "讨论", "结论", "局限性", "参考文献", "致谢", "附录"
    ]

    private static func level(_ token: Substring, separate: Bool) -> Int? {
        let label = token.last == "." ? token.dropLast() : token
        let numbers = label.split(separator: ".", omittingEmptySubsequences: false)
        guard let first = numbers.first, (1...4).contains(numbers.count) else { return nil }
        for (offset, part) in numbers.enumerated() {
            if offset == 0, part.count == 1, let a = first.first, a.isASCII, a.isUppercase,
               separate || token.last == "." || numbers.count > 1 { continue }
            guard (1...2).contains(part.count), part.first != "0",
                  part.allSatisfy({ $0.isASCII && $0.isNumber }) else { return nil }
        }
        return numbers.count - 1
    }

    /// Conservative fallback for documents without a publisher outline.
    /// A number in a table, a running header or a bold phrase alone is not a heading.
    public static func infer(page: Int, lines: [Line]) -> [ReadingSection] {
        let sizes = lines.filter { $0.text.count >= 16 && $0.size.isFinite && $0.size > 0 }.map(\.size).sorted()
        guard sizes.count >= 3 else { return [] }
        let body = sizes[sizes.count / 2]
        func prominent(_ line: Line) -> Bool {
            (line.bold || line.size > body * 1.065) && line.size >= body * 0.92 &&
                line.size <= body * 1.7 && line.width > 0 && (0.035...0.96).contains(line.y)
        }
        var result = [ReadingSection]()
        var index = 0
        while index < lines.count {
            let start = lines[index]
            index += 1
            guard prominent(start), !start.text.isEmpty, start.text.count < 160 else { continue }
            var titleLine = start
            var text = start.text
            let parts = text.split(separator: " ", maxSplits: 1)
            let depth: Int
            if familiar.contains(text.lowercased()) {
                depth = 0
            } else if let token = parts.first, let tier = level(token, separate: parts.count == 1) {
                if parts.count == 1 {
                    guard index < lines.count else { continue }
                    let other = lines[index]
                    let gap = other.x - start.x - start.width
                    guard prominent(other), abs(start.y - other.y) < 0.005,
                          (-0.004...0.065).contains(gap), abs(start.size - other.size) < 1.2 else { continue }
                    titleLine = other
                    text += " " + other.text
                    index += 1
                }
                depth = tier
            } else if text.range(of: #"^(第[一二三四五六七八九十百0-9]{1,4}[章节]|[一二三四五六七八九十]{1,3}、)"#,
                                 options: .regularExpression) != nil {
                depth = 0
            } else { continue }
            guard text.count <= 160, text.filter(\.isLetter).count >= 2,
                  !text.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains),
                  ![".", "。", ":", "：", ";"].contains(where: text.hasSuffix) else { continue }
            // Continue a wrapped heading only when type, indentation and leading agree.
            if index < lines.count, titleLine.width > 0.25 {
                let tail = lines[index]
                if tail.bold && titleLine.bold && abs(tail.size - titleLine.size) < 0.35 &&
                    abs(tail.x - titleLine.x) < 0.008 && (0.009...0.024).contains(tail.y - titleLine.y) &&
                    text.count + tail.text.count < 160 && tail.text.first?.isLetter == true &&
                    !tail.text.contains(":") && !familiar.contains(tail.text.lowercased()) {
                    text += " " + tail.text
                    index += 1
                }
            }
            let point = PDFPoint(x: start.x + start.width / 2, y: start.y)
            result.append(ReadingSection(title: text, level: depth, page: page, point: point))
        }
        // Front matter often uses superscript affiliation numbers in the
        // same type as headings. An explicit abstract ends that front matter.
        if page == 1, let first = result.firstIndex(where: { ["abstract", "摘要"].contains($0.title.lowercased()) }) {
            result.removeFirst(first)
        }
        return result
    }
}
