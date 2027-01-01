// Run release builds of the two libraries in separate processes, outside Papers.
import AppKit
#if canImport(SwiftMath)
import SwiftMath
#else
import iosMath
#endif

struct Sample: Decodable {
    let latex: String
    let display: Bool
}

@MainActor func inspect(_ item: Sample, capture: URL?) -> (String, Int) {
    #if canImport(SwiftMath)
    if let flag = CommandLine.arguments.firstIndex(of: "--reader") {
        let font = CGFloat(Int(CommandLine.arguments[flag + 1])!)
        let width = CGFloat(Int(CommandLine.arguments[flag + 2])!)
        var budget = FormulaLayout.pixelBudget
        guard let formula = FormulaLayout(item.latex, display: item.display, pointSize: font, color: .black,
                                          available: width),
              let raster = formula.raster(scale: 3, budget: &budget) else { return ("literal", 0) }
        // Independently redraw the unbounded line against the final crop.
        // Measuring the clipped bitmap alone cannot detect missing strokes.
        return measure(raster.size, scale: 3, capture: capture) { context in
            context.translateBy(x: raster.offset.x, y: raster.offset.y)
            formula.line.draw(context)
        }
    }
    #endif
    let label = MTMathUILabel(frame: .zero)
    label.fontSize = 17
    label.displayErrorInline = false
    label.textColor = .black
    #if canImport(SwiftMath)
    label.labelMode = item.display ? .display : .text
    #else
    label.mode = item.display ? .display : .text
    #endif
    label.latex = item.latex
    guard label.error == nil, label.mathList != nil else { return ("rejected", 0) }
    let size = label.intrinsicContentSize
    guard (0.01...2048).contains(size.width), (0.01...512).contains(size.height) else {
        return ("invalidSize", 0)
    }
    label.frame = CGRect(origin: .zero, size: size)
    label.layoutSubtreeIfNeeded()
    return measure(size, capture: capture) { _ in label.draw(label.bounds) }
}

// The white guard band is visible to the probe only. Any significant
// ink there would have been cut off by the attachment bounds.
func ink(_ pixels: UnsafeRawBufferPointer, width: Int, height: Int, pad: Int) -> String {
    let row = width * 4
    let top = row * pad, bottom = row * (height - pad)
    func dark(_ range: Range<Int>) -> Bool { pixels[range].contains { $0 < 160 } }
    if dark(0..<top) || dark(bottom..<pixels.count) { return "verticalClip" }
    var inside = false
    for start in stride(from: top, to: bottom, by: row) {
        let left = start + pad * 4, right = start + row - pad * 4
        if dark(start..<left) || dark(right..<(start + row)) { return "horizontalClip" }
        if !inside { inside = dark(left..<right) }
    }
    return inside ? "ink" : "blank"
}

@MainActor func measure(_ size: CGSize, scale: CGFloat = 2, capture: URL?, draw: (CGContext) -> Void) -> (String, Int) {
    let pad = Int(scale) * 4
    let width = Int(ceil(size.width * scale)) + pad * 2, height = Int(ceil(size.height * scale)) + pad * 2
    guard let bitmap = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
                                 bytesPerRow: 4 * width, space: CGColorSpaceCreateDeviceRGB(),
                                 bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue),
          let data = bitmap.data else { return ("allocation", 0) }
    bitmap.setFillColor(NSColor.white.cgColor)
    bitmap.fill(CGRect(x: 0, y: 0, width: width, height: height))
    bitmap.translateBy(x: CGFloat(pad), y: CGFloat(pad))
    bitmap.scaleBy(x: scale, y: scale)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(cgContext: bitmap, flipped: false)
    draw(bitmap)
    NSGraphicsContext.restoreGraphicsState()
    bitmap.flush()
    if let capture, let image = bitmap.makeImage() {
        let rep = NSBitmapImageRep(cgImage: image)
        guard let png = rep.representation(using: .png, properties: [:]),
              (try? png.write(to: capture)) != nil else { return ("capture", 0) }
    }
    let pixels = UnsafeRawBufferPointer(start: data, count: 4 * width * height)
    return (ink(pixels, width: width, height: height, pad: pad), Int(ceil(size.width)))
}

@MainActor func verifyEdges() {
    // A visible centre must not hide a clipped index, accent or descender.
    for (x, y, state) in [(1, 1, "ink"), (-1, 1, "horizontalClip"), (4, 1, "horizontalClip"),
                          (1, -1, "verticalClip"), (1, 4, "verticalClip")] {
        let (actual, _) = measure(CGSize(width: 4, height: 4), scale: 3, capture: nil) { context in
            context.setFillColor(NSColor.black.cgColor)
            context.fill(CGRect(x: 2, y: 2, width: 1, height: 1))
            context.fill(CGRect(x: x, y: y, width: 1, height: 1))
        }
        precondition(actual == state)
    }
}

#if canImport(SwiftMath)
/// Use the reader's real field order and per-paragraph pixel budget. The
/// isolated expression probe above still checks ink outside the final crop.
@MainActor func checkParagraphs(_ points: CGFloat) throws {
    var fields = 0, formulas = 0, drawn = 0, additional = 0
    var baselinePixels = 0, sharedPixels = 0
    var baselineTime: UInt64 = 0, sharedTime: UInt64 = 0
    let decoder = JSONDecoder()
    while let line = readLine() {
        let items = try decoder.decode([Sample].self, from: Data(line.utf8))
        fields += 1
        formulas += items.count
        autoreleasepool {
            @MainActor func draw(shared: Bool) -> [FormulaLayout.Raster?] {
                let start = DispatchTime.now().uptimeNanoseconds
                var budget = FormulaLayout.pixelBudget
                var paragraph = FormulaLayout.Paragraph(pointSize: points, color: .black, available: 340, scale: 3)
                let results = items.prefix(FormulaLayout.inlineLimit).reversed().map { sample in
                    if shared { return paragraph.raster(sample.latex, display: sample.display) }
                    let layout = FormulaLayout(sample.latex, display: sample.display, pointSize: points,
                                               color: .black, available: 340)
                    return layout?.raster(scale: 3, budget: &budget)
                }
                let duration = DispatchTime.now().uptimeNanoseconds - start
                if shared {
                    sharedTime += duration
                    sharedPixels += FormulaLayout.pixelBudget - paragraph.remaining
                } else {
                    baselineTime += duration
                    baselinePixels += FormulaLayout.pixelBudget - budget
                }
                return results
            }
            // Alternate which path sees the font caches first.
            let first = fields.isMultiple(of: 2)
            let a = draw(shared: first), b = draw(shared: !first)
            for (before, after) in zip(first ? b : a, first ? a : b) {
                guard let before else {
                    if after != nil { additional += 1 }
                    continue
                }
                guard let after, before.size == after.size, before.offset == after.offset,
                      before.descent == after.descent, let x = before.bitmap.dataProvider?.data,
                      let y = after.bitmap.dataProvider?.data, CFEqual(x, y) else {
                    fatalError("Paragraph rendering changed a previously usable formula")
                }
                drawn += 1
            }
        }
    }
    let report = ["points": Int(points), "fields": fields, "formulas": formulas, "compared": drawn,
                  "additional": additional, "baselinePixels": baselinePixels, "sharedPixels": sharedPixels,
                  "baselineMicroseconds": Int(baselineTime / 1000), "sharedMicroseconds": Int(sharedTime / 1000)]
    print("PARAGRAPHS\t" + String(decoding: try JSONEncoder().encode(report), as: UTF8.self))
}
#endif

@main struct Runner {
    @MainActor static func main() throws {
        _ = NSApplication.shared
        #if canImport(SwiftMath)
        if CommandLine.arguments[1] == "--paragraphs" {
            return try checkParagraphs(CGFloat(Int(CommandLine.arguments[2])!))
        }
        #endif
        verifyEdges()
        let folder = URL(fileURLWithPath: CommandLine.arguments[1])
        let first = Int(CommandLine.arguments[2])!
        let controls = Int(CommandLine.arguments[3])!
        let decoder = JSONDecoder()
        var index = 0
        while let line = readLine() {
            defer { index += 1 }
            guard index >= first else { continue }
            let sample = try decoder.decode(Sample.self, from: Data(line.utf8))
            print("BEGIN\t\(index)")
            fflush(stdout)
            let capture = index < controls ? folder.appendingPathComponent("\(index).png") : nil
            let start = DispatchTime.now().uptimeNanoseconds
            let (state, width) = autoreleasepool { inspect(sample, capture: capture) }
            let micros = (DispatchTime.now().uptimeNanoseconds - start) / 1000
            print("RESULT\t\(index)\t\(state)\t\(micros)\t\(width)")
            fflush(stdout)
        }
    }
}
