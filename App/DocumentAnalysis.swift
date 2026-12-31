import Foundation
import PDFKit
import PapersCore

struct PDFHit: Identifiable, Sendable {
    let page: Int
    let range: NSRange
    let term, context: String
    var id: String { "\(page)-\(range.location)" }
}

/// The view, search and layout never share PDFKit objects. Keep only one rendered page at a time.
actor DocumentAnalysis {
    let url: URL
    private var layouts = [Int: [ReadingRegion]]()

    init(url: URL) { self.url = url }

    func regions(_ index: Int, spread: Bool, translated: Bool) throws -> [ReadingRegion] {
        let key = index * 2 + (translated ? 1 : 0)
        if let saved = layouts[key] { return saved }
        guard let pdf = CGPDFDocument(url as CFURL), let page = pdf.page(at: index),
              let doc = PDFDocument(url: url), let text = doc.page(at: index - 1) else { throw PDFError.unreadable }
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

    static let hitLimit = 300

    func find(_ query: String) throws -> [PDFHit] {
        guard !query.isEmpty, let document = PDFDocument(url: url) else { return [] }
        var hits = [PDFHit]()
        for index in 0..<document.pageCount {
            try Task.checkCancellation()
            autoreleasepool {
                guard let text = document.page(at: index)?.string as NSString? else { return }
                var start = 0
                while start < text.length && hits.count < Self.hitLimit {
                    let match = text.range(of: query, options: [.caseInsensitive, .diacriticInsensitive],
                                           range: NSRange(location: start, length: text.length - start))
                    guard match.location != NSNotFound, match.length > 0 else { break }
                    let low = max(0, match.location - 45)
                    let stop = min(text.length, NSMaxRange(match) + 70)
                    let around = text.rangeOfComposedCharacterSequences(for: NSRange(location: low, length: stop - low))
                    let snippet = text.substring(with: around)
                        .replacingOccurrences(of: "\n", with: " ")
                    hits.append(PDFHit(page: index + 1, range: match, term: text.substring(with: match), context: snippet))
                    start = NSMaxRange(match)
                }
            }
            if hits.count >= Self.hitLimit { break }
        }
        return hits
    }
}
