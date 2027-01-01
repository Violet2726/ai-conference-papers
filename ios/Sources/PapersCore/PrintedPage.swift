#if canImport(UIKit) && canImport(PDFKit)
import PDFKit
import UIKit

public extension ReadingLandmark {
    /// PDFKit's "line" may cover a formula, its label and several baselines.
    /// Keep type runs separate so the core can measure the printed label
    /// without taking the bounds of the entire expression for its baseline.
    static func printedLines(on page: PDFPage?) -> [Line] {
        guard let page, page.rotation % 360 == 0, (1...100_000).contains(page.numberOfCharacters),
              let attributed = page.attributedString, attributed.length <= 100_000 else { return [] }
        let box = page.bounds(for: .cropBox)
        guard box.width > 0, box.height > 0 else { return [] }

        let text = attributed.string as NSString
        let ink = CharacterSet.whitespacesAndNewlines.inverted
        var lines = [Line]()
        var cursor = 0
        while cursor < text.length && lines.count < 2048 && !Task.isCancelled {
            var end = 0, contentEnd = 0
            text.getLineStart(nil, end: &end, contentsEnd: &contentEnd, for: NSRange(location: cursor, length: 0))
            guard end > cursor else { break }
            let row = NSRange(location: cursor, length: contentEnd - cursor)
            cursor = end
            guard row.length > 0, NSMaxRange(row) <= page.numberOfCharacters else { continue }
            var index = row.location
            while index < contentEnd && lines.count < 2048 && !Task.isCancelled {
                var run = NSRange()
                let value = attributed.attribute(.font, at: index, longestEffectiveRange: &run, in: row)
                guard NSMaxRange(run) > index else { break }
                index = NSMaxRange(run)
                guard run.length <= 512, let font = value as? UIFont, font.pointSize > 0,
                      font.pointSize.isFinite else { continue }
                let first = text.rangeOfCharacter(from: ink, options: [], range: run)
                guard first.location != NSNotFound else { continue }
                let last = text.rangeOfCharacter(from: ink, options: .backwards, range: run)
                let range = NSRange(location: first.location, length: NSMaxRange(last) - first.location)
                guard let selection = page.selection(for: range) else { continue }
                let rect = selection.bounds(for: page)
                guard rect.width > 0, rect.height > 0, rect.intersects(box),
                      rect.width.isFinite, rect.minX.isFinite, rect.maxY.isFinite else { continue }
                let name = font.fontName
                let bold = font.fontDescriptor.symbolicTraits.contains(.traitBold) ||
                    name.localizedCaseInsensitiveContains("bold") || name.localizedCaseInsensitiveContains("cmbx")
                lines.append(Line(text: text.substring(with: range), bold: bold, size: font.pointSize,
                                  x: (rect.minX - box.minX) / box.width, y: (box.maxY - rect.maxY) / box.height,
                                  width: rect.width / box.width, font: name.utf8.count <= 128 ? name : nil))
            }
        }
        return lines
    }

    /// Render only the requested region. A missing crop leaves a usable
    /// page destination, without presenting an unreliable preview.
    static func thumbnail(of page: CGPDFPage, pixels: Int, equation: EquationWindow? = nil) throws -> CGImage? {
        guard let image = try printedRegion(of: page, pixels: pixels, equation: equation) else { return nil }
        guard let equation else { return image }
        let width = image.width
        let height = image.height
        // Analyse the bytes of the exact immutable image being cropped.
        guard image.bytesPerRow == width * 4, let pixels = image.dataProvider?.data,
              let frame = try equation.crop(pixels as Data, width: width, height: height) else { return nil }
        return image.cropping(to: CGRect(x: frame.x, y: frame.y, width: frame.width, height: frame.height))
    }

    /// Original page or padded equation region, before whitespace analysis.
    static func printedRegion(of page: CGPDFPage, pixels: Int, equation: EquationWindow?) throws -> CGImage? {
        try Task.checkCancellation()
        guard (32...1024).contains(pixels) else { return nil }
        let box = page.getBoxRect(.cropBox)
        let rotated = page.rotationAngle % 180 != 0
        let w = rotated ? box.height : box.width
        let h = rotated ? box.width : box.height
        guard w >= 1, h >= 1, w.isFinite, h.isFinite else { return nil }
        // Render only the requested window. The core finds the whitespace
        // surrounding the original expression, including its scripts.
        let crop = equation.map {
            CGRect(x: $0.x * w, y: (1 - $0.y - $0.height) * h, width: $0.width * w, height: $0.height * h)
        } ?? CGRect(x: 0, y: 0, width: w, height: h)
        guard crop.width > 0, crop.height > 0 else { return nil }
        let factor = CGFloat(pixels) / max(crop.width, crop.height)
        let width = max(1, Int((crop.width * factor).rounded()))
        let height = max(1, Int((crop.height * factor).rounded()))
        guard let surface = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
            bytesPerRow: width * 4, space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue)
        else { return nil }
        let area = CGRect(x: 0, y: 0, width: width, height: height)
        surface.setFillColor(gray: 1, alpha: 1)
        surface.fill(area)
        // Resolve the PDF's own crop origin and rotation at page size. A
        // zoomed partial page is a viewport, not a page fitting rectangle.
        let full = CGRect(x: 0, y: 0, width: w, height: h)
        surface.scaleBy(x: factor, y: factor)
        surface.translateBy(x: -crop.minX, y: -crop.minY)
        surface.concatenate(page.getDrawingTransform(.cropBox, rect: full, rotate: 0, preserveAspectRatio: true))
        surface.drawPDFPage(page)
        try Task.checkCancellation()
        return surface.makeImage()
    }
}
#endif
