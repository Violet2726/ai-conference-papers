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

@main struct Runner {
    @MainActor static func main() throws {
        _ = NSApplication.shared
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
