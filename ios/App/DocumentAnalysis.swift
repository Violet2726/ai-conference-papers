import Foundation
import PDFKit
import PapersCore

struct PDFHit: Identifiable, Sendable {
    let page: Int
    let range: NSRange
    let snippet: SearchEvidence.Snippet
    var id: String { "\(page)-\(range.location)" }
}

/// The view, search and layout never share PDFKit objects. Keep only one rendered page at a time.
actor DocumentAnalysis {
    let url: URL
    private let previewBytes: Int?
    private var layouts = [Int: [ReadingRegion]]()
    private var thumbnails: CGPDFDocument?
    var outline: DocumentContents?
    var landmarks = [ReadingLandmark.Side?: DocumentContents]()

    init(url: URL, previewBytes: Int? = nil) {
        self.url = url
        self.previewBytes = previewBytes
    }

    /// Keep the drawing handle only while the page browser is in use.
    /// Library rows perform one-shot renders and retain no open document.
    func browse(_ active: Bool) {
        thumbnails = active ? CGPDFDocument(url as CFURL) : nil
    }

    func thumbnail(_ index: Int, pixels: Int, equation: ReadingLandmark.EquationWindow? = nil) throws -> CGImage {
        try Task.checkCancellation()
        if let previewBytes {
            let info = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
            guard info.isRegularFile == true, info.isSymbolicLink == false, info.fileSize == previewBytes
            else { throw PDFError.changed }
        }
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

    func excerptMatches(_ quote: String, index: Int) throws -> [NSRange] {
        try Task.checkCancellation()
        guard let document = PDFDocument(url: url), let page = document.page(at: index - 1),
              let text = page.string else { return [] }
        let matches = try PDFTextSearch(quote).matches(in: text, limit: 65)
        return matches.count > 64 ? [] : matches.map(\.range)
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
            try autoreleasepool {
                guard let page = document.page(at: index)?.string else { return }
                for match in try search.matches(in: page, limit: Self.hitLimit - count) {
                    hits.append(PDFHit(page: index + 1, range: match.range, snippet: match.snippet))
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
