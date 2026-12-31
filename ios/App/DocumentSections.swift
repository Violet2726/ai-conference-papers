import PDFKit
import PapersCore

struct DocumentContents: Sendable {
    let entries: [ReadingLandmark]
    let inferred: Bool
    let truncated: Bool
}

extension DocumentAnalysis {
    /// Publisher destinations take priority. Only scan text when a
    /// requested index cannot be served directly by the PDF.
    func index(preferOutline: Bool, side: ReadingLandmark.Side?,
               progress: @MainActor @Sendable (Int, Int) -> Void) async throws -> DocumentContents {
        if preferOutline, let outline, !outline.entries.isEmpty { return outline }
        if (!preferOutline || outline != nil), let cached = landmarks[side] { return cached }
        guard let document = PDFDocument(url: url) else { throw PDFError.unreadable }
        if preferOutline, let root = document.outlineRoot {
            let found = try Self.embedded(root, in: document)
            outline = found
            if !found.entries.isEmpty { return found }
        }
        if let cached = landmarks[side] { return cached }
        var entries = [ReadingLandmark]()
        var truncated = false
        if document.allowsCopying {
            for page in 0..<document.pageCount {
                try Task.checkCancellation()
                let matches = try autoreleasepool {
                    guard let sheet = document.page(at: page) else { throw PDFError.unreadable }
                    return try ReadingLandmark.infer(page: page + 1, height: sheet.bounds(for: .cropBox).height,
                                                      lines: ReadingLandmark.printedLines(on: sheet), side: side)
                }
                let capacity = 2048 - entries.count
                entries.append(contentsOf: matches.prefix(capacity))
                if entries.count == 2048 {
                    truncated = page + 1 < document.pageCount || matches.count > capacity
                    break
                }
                if page % 4 == 0 { await progress(page + 1, document.pageCount) }
            }
        }
        try Task.checkCancellation()
        let found = DocumentContents(entries: entries, inferred: true, truncated: truncated)
        landmarks[side] = found
        return found
    }

    private static func embedded(_ root: PDFOutline, in document: PDFDocument) throws -> DocumentContents {
        var headings = [ReadingLandmark]()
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
                        headings.append(ReadingLandmark(title: title, level: level, page: target + 1,
                                                       point: Self.anchor(destination.point, page: page)))
                    }
                }
                try visit(item, level: level + 1)
            }
        }
        try visit(root, level: 0)
        return DocumentContents(entries: headings, inferred: false, truncated: skipped)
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

    func titleEvidence() throws -> (String?, [ReadingLandmark.Line]) {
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
        return (title, document.allowsCopying ? ReadingLandmark.printedLines(on: document.page(at: 0)) : [])
    }
}
