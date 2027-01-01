import Foundation
import PDFKit
import PapersCore

struct PDFHit: Identifiable, Sendable {
    let page: Int
    let range: NSRange
    let before, match, after: String
    var id: String { "\(page)-\(range.location)" }
}

/// The view, search and layout never share PDFKit objects. Keep only one rendered page at a time.
actor DocumentAnalysis {
    let url: URL
    private var layouts = [Int: [ReadingRegion]]()
    private var thumbnails: CGPDFDocument?
    var outline: DocumentContents?
    var landmarks = [ReadingLandmark.Side?: DocumentContents]()

    init(url: URL) { self.url = url }

    /// Keep the drawing handle only while the page browser is in use.
    /// Library rows perform one-shot renders and retain no open document.
    func browse(_ active: Bool) {
        thumbnails = active ? CGPDFDocument(url as CFURL) : nil
    }

    func thumbnail(_ index: Int, pixels: Int, equation: ReadingLandmark.EquationWindow? = nil) throws -> CGImage {
        try Task.checkCancellation()
        guard let document = thumbnails ?? CGPDFDocument(url as CFURL), let page = document.page(at: index),
              let image = try ReadingLandmark.thumbnail(of: page, pixels: pixels, equation: equation)
        else { throw PDFError.unreadable }
        return image
    }

    func regions(_ index: Int, spread: Bool, translated: Bool) throws -> [ReadingRegion] {
        try Task.checkCancellation()
        let key = index * 2 + (translated ? 1 : 0)
        if let saved = layouts[key] { return saved }
        guard let doc = PDFDocument(url: url), let text = doc.page(at: index - 1),
              let page = text.pageRef else { throw PDFError.unreadable }
        let box = page.getBoxRect(.cropBox)
        let rotated = page.rotationAngle % 180 != 0
        let width = rotated ? box.height : box.width
        let height = rotated ? box.width : box.height
        let w = 432, total = spread ? w * 2 : w
        let ratio = height / width
        let fallback = [spread ? ReadingRegion.full.inSpread(translated: translated) : .full]
        guard ratio > 0.1 && ratio < 4.1 else { return fallback }
        let h = Int((Double(total) * ratio).rounded())
        guard h <= 2048 else { return fallback }
        var gray = [UInt8](repeating: 255, count: w * h)
        try gray.withUnsafeMutableBytes { bytes in
            guard let context = CGContext(data: bytes.baseAddress, width: w, height: h, bitsPerComponent: 8,
                                          bytesPerRow: w, space: CGColorSpaceCreateDeviceGray(),
                                          bitmapInfo: CGImageAlphaInfo.none.rawValue) else { throw PDFError.unreadable }
            let rect = CGRect(x: translated && spread ? -w : 0, y: 0, width: total, height: h)
            context.concatenate(page.getDrawingTransform(.cropBox, rect: rect, rotate: 0, preserveAspectRatio: true))
            context.drawPDFPage(page)
        }
        try Task.checkCancellation()
        let areas = ReadingLayout.regions(gray: gray, width: w, height: h, characters: text.numberOfCharacters)
        let result = spread ? areas.map { $0.inSpread(translated: translated) } : areas
        if layouts.count >= 24 { layouts.removeAll(keepingCapacity: true) }
        layouts[key] = result
        return result
    }

    func uniqueMatch(for quote: PDFExcerpt, index: Int, spread: Bool) throws -> NSRange? {
        try Task.checkCancellation()
        guard let document = PDFDocument(url: url), let page = document.page(at: index - 1),
              let text = page.string else { return nil }
        let matches = PDFTextSearch(quote.text).ranges(in: text, limit: spread ? 12 : 2)
        if !spread { return matches.count == 1 ? matches.first : nil }
        guard matches.count < 12 else { return nil }
        let bounds = page.bounds(for: .cropBox)
        let candidates = matches.filter { range in
            guard let selection = page.selection(for: range) else { return false }
            let rect = selection.bounds(for: page)
            return quote.translated ? rect.minX >= bounds.midX : rect.maxX <= bounds.midX
        }
        return candidates.count == 1 ? candidates.first : nil
    }

    static let hitLimit = 300

    /// Release page objects eagerly and publish incremental, ordered hits.
    func find(_ query: String, update: @MainActor @Sendable ([PDFHit], Int, Int) -> Void) async throws {
        guard !query.isEmpty, let document = PDFDocument(url: url) else { throw PDFError.unreadable }
        let search = PDFTextSearch(query)
        var hits = [PDFHit]()
        var count = 0
        for index in 0..<document.pageCount {
            try Task.checkCancellation()
            autoreleasepool {
                guard let page = document.page(at: index)?.string else { return }
                let text = page as NSString
                for range in search.ranges(in: page, limit: Self.hitLimit - count) {
                    let start = max(0, range.location - 42)
                    let end = min(text.length, NSMaxRange(range) + 66)
                    let context = text.rangeOfComposedCharacterSequences(for: NSRange(location: start, length: end - start))
                    let before = NSRange(location: context.location, length: range.location - context.location)
                    let after = NSRange(location: NSMaxRange(range), length: NSMaxRange(context) - NSMaxRange(range))
                    hits.append(PDFHit(page: index + 1, range: range, before: text.substring(with: before),
                                       match: text.substring(with: range), after: text.substring(with: after)))
                    count += 1
                }
            }
            if count == Self.hitLimit || index == 0 || index % 8 == 7 || index + 1 == document.pageCount {
                try Task.checkCancellation()
                await update(hits, index + 1, document.pageCount)
                hits.removeAll(keepingCapacity: true)
            }
            if count == Self.hitLimit { break }
        }
    }
}
