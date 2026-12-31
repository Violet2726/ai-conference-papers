import PDFKit
import UIKit
import PapersCore

struct DocumentContents: Sendable {
    let headings: [ReadingSection]
    let inferred: Bool
    let truncated: Bool
}

extension DocumentAnalysis {
    /// Access the outline before extracting any text. Construct the index on
    /// demand, with cancellation between pages and a bound on untrusted input.
    func sections(progress: @MainActor @Sendable (Int, Int) -> Void) async throws -> DocumentContents {
        if let contents { return contents }
        guard let document = PDFDocument(url: url) else { throw PDFError.unreadable }
        if let outline = document.outlineRoot {
            let found = try Self.embedded(outline, in: document)
            if !found.headings.isEmpty {
                contents = found
                return found
            }
        }
        var headings = [ReadingSection]()
        var scanned = 0
        if document.allowsCopying {
            for index in 0..<document.pageCount {
                try Task.checkCancellation()
                let matches = autoreleasepool {
                    ReadingSection.infer(page: index + 1, lines: Self.printedLines(document.page(at: index)))
                }
                headings.append(contentsOf: matches.prefix(1024 - headings.count))
                scanned += 1
                if headings.count == 1024 { break }
                if index % 4 == 0 {
                    await progress(scanned, document.pageCount)
                }
            }
        }
        try Task.checkCancellation()
        let found = DocumentContents(headings: headings, inferred: true,
            truncated: headings.count == 1024 || (scanned > 0 && scanned < document.pageCount))
        contents = found
        return found
    }

    private static func embedded(_ root: PDFOutline, in document: PDFDocument) throws -> DocumentContents {
        var headings = [ReadingSection]()
        var remaining = 2048
        var skipped = false
        func visit(_ parent: PDFOutline, level: Int) throws {
            guard parent.numberOfChildren > 0 else { return }
            guard level < 12 else { skipped = true; return }
            for index in 0..<parent.numberOfChildren {
                try Task.checkCancellation()
                guard remaining > 0, headings.count < 1024 else { skipped = true; return }
                remaining -= 1
                guard let item = parent.child(at: index) else { continue }
                if let destination = item.destination ?? (item.action as? PDFActionGoTo)?.destination,
                   let page = destination.page, let label = item.label {
                    let title = label.prefix(512).split(whereSeparator: \.isWhitespace).joined(separator: " ")
                    let target = document.index(for: page)
                    if !title.isEmpty, (0..<document.pageCount).contains(target) {
                        headings.append(ReadingSection(title: title, level: level, page: target + 1,
                                                       point: Self.anchor(destination.point, page: page)))
                    }
                }
                try visit(item, level: level + 1)
            }
        }
        try visit(root, level: 0)
        return DocumentContents(headings: headings, inferred: false, truncated: skipped)
    }

    private static func anchor(_ point: CGPoint, page: PDFPage) -> PDFPoint? {
        let box = page.bounds(for: .cropBox)
        guard box.width > 0, box.height > 0, point.y.isFinite,
              abs(point.y - box.midY) < box.height * 2 else { return nil }
        let x = point.x.isFinite && abs(point.x - box.midX) < box.width * 2
            ? (point.x - box.minX) / box.width : 0.5
        let y = (point.y - box.minY) / box.height
        switch (page.rotation % 360 + 360) % 360 {
        case 90: return PDFPoint(x: y, y: x)
        case 180: return PDFPoint(x: 1 - x, y: y)
        case 270: return PDFPoint(x: 1 - y, y: 1 - x)
        default: return PDFPoint(x: x, y: 1 - y)
        }
    }

    func titleEvidence() throws -> (String?, [ReadingSection.Line]) {
        guard url.isFileURL else { throw PDFError.unreadable }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        try Task.checkCancellation()
        let info = try url.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
        guard info.isRegularFile == true, info.isSymbolicLink != true,
              (1...PDFBackup.maxFileBytes).contains(info.fileSize ?? 0) else { throw PDFError.size }
        guard let document = PDFDocument(url: url) else { throw PDFError.unreadable }
        guard !document.isLocked else { throw PDFError.locked }
        let title = document.documentAttributes?[PDFDocumentAttribute.titleAttribute] as? String
        return (title, document.allowsCopying ? Self.printedLines(document.page(at: 0)) : [])
    }

    private static func printedLines(_ page: PDFPage?) -> [ReadingSection.Line] {
        guard let page, page.rotation % 360 == 0, (1...100_000).contains(page.numberOfCharacters),
              let attributed = page.attributedString, attributed.length <= 100_000 else { return [] }
        let box = page.bounds(for: .cropBox)
        guard box.width > 0, box.height > 0 else { return [] }
        let text = attributed.string as NSString
        var lines = [ReadingSection.Line]()
        var cursor = 0
        while cursor < text.length && lines.count < 2048 && !Task.isCancelled {
            var end = 0, contentEnd = 0
            text.getLineStart(nil, end: &end, contentsEnd: &contentEnd, for: NSRange(location: cursor, length: 0))
            guard end > cursor else { break }
            let raw = NSRange(location: cursor, length: contentEnd - cursor)
            cursor = end
            guard (1...512).contains(raw.length), NSMaxRange(raw) <= page.numberOfCharacters else { continue }
            let first = text.rangeOfCharacter(from: .whitespacesAndNewlines.inverted, options: [], range: raw)
            guard first.location != NSNotFound,
                  let font = attributed.attribute(.font, at: first.location, effectiveRange: nil) as? UIFont,
                  let selection = page.selection(for: raw) else { continue }
            let rect = selection.bounds(for: page)
            guard rect.width > 0, rect.height > 0, rect.intersects(box) else { continue }
            let bold = font.fontDescriptor.symbolicTraits.contains(.traitBold) || font.fontName.lowercased().contains("bold")
            lines.append(.init(text: text.substring(with: raw), bold: bold, size: font.pointSize,
                               x: (rect.minX - box.minX) / box.width, y: (box.maxY - rect.maxY) / box.height,
                               width: rect.width / box.width))
        }
        return lines
    }
}
