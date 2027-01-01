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
    if CommandLine.arguments.contains("--reader") {
        guard let formula = FormulaLayout(item.latex, display: item.display, pointSize: 17, color: .black,
                                          available: 340) else { return ("literal", 0) }
        return measure(formula.size, capture: capture) { formula.line.draw($0) }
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

@MainActor func measure(_ size: CGSize, capture: URL?, draw: (CGContext) -> Void) -> (String, Int) {
    let width = Int(ceil(size.width * 2)) + 12, height = Int(ceil(size.height * 2)) + 12
    guard let bitmap = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
                                 bytesPerRow: 4 * width, space: CGColorSpaceCreateDeviceRGB(),
                                 bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue),
          let data = bitmap.data else { return ("allocation", 0) }
    bitmap.setFillColor(NSColor.white.cgColor)
    bitmap.fill(CGRect(x: 0, y: 0, width: width, height: height))
    bitmap.translateBy(x: 6, y: 6)
    bitmap.scaleBy(x: 2, y: 2)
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
    return (pixels.contains { $0 < 160 } ? "ink" : "blank", Int(ceil(size.width)))
}

@main struct Runner {
    @MainActor static func main() throws {
        _ = NSApplication.shared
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
