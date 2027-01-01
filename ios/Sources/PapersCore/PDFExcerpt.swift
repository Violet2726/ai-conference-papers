import Foundation

/// Page anchors survive plain-text note sync. Never assume an excerpt still
/// belongs to the same PDF if the user has edited it or changed editions.
public struct PDFExcerpt: Identifiable, Equatable, Sendable {
    public let id: Int
    public let page: Int
    public let translated: Bool
    public let text: String

    public var label: String { (translated ? "译文" : "原文") + "第 \(page) 页" }

    public func accepts(_ file: PDFFile) -> Bool {
        localPage(in: file) != nil
    }

    public func localPage(in file: PDFFile) -> Int? {
        switch file.origin.kind {
        case .original where translated, .monolingual where !translated: return nil
        default: return file.localPage(for: page)
        }
    }

    /// Keep the printed source number, including for translations of a page range.
    public static func passage(_ text: String, page: Int?, translated: Bool) -> String {
        let label = translated ? "译文" : "原文"
        let section = page.map { "第 \($0) 页" } ?? "摘要"
        return "〔" + label + section + "〕\n" + text
    }

    public static func read(_ note: String) -> [PDFExcerpt] {
        let lines = note.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
        var excerpts = [PDFExcerpt]()
        var index = 0
        while index < lines.count {
            let marker = lines[index]
            index += 1
            let original = marker.hasPrefix("〔原文第 ")
            guard (original || marker.hasPrefix("〔译文第 ")), marker.hasSuffix(" 页〕"),
                  let page = Int(marker.dropFirst(5).dropLast(3)), page > 0, page <= Int32.max else { continue }
            let first = index
            while index < lines.count && !lines[index].isEmpty {
                if lines[index].hasPrefix("〔") && lines[index].hasSuffix("〕") { break }
                index += 1
            }
            let text = lines[first..<index].joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty { excerpts.append(Self(id: first, page: page, translated: !original, text: text)) }
        }
        return excerpts
    }
}
