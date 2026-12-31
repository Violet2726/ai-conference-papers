import Foundation

/// A local navigation target. Coordinates always refer to the entire
/// displayed crop box, including both columns of a bilingual spread.
public struct ReadingLandmark: Sendable, Equatable, Decodable {
    public enum Kind: String, Sendable, Decodable {
        case section, figure, table, algorithm, equation
    }
    public enum Side: String, Sendable, Encodable { case left, right }
    public enum Placement: String, Sendable, Decodable { case upper, middle, lower }

    public let kind: Kind
    public let title: String
    public let level: Int
    public let page: Int
    public let point: PDFPoint?
    public let placement: Placement
    public let window: EquationWindow?

    /// A padded area of the original page, in top-left fractions.
    public struct EquationWindow: Decodable, Equatable, Sendable {
        public let x, y, width, height: Double

        public struct Crop: Decodable, Equatable, Sendable {
            public let x, y, width, height: Int
        }

        /// Packed RGBX, composited on white. Never redraw scientific notation from extracted text.
        public func crop(_ pixels: Data, width: Int, height: Int) throws -> Crop? {
            struct Excerpt: Decodable { let crop: Crop? }
            let result: Excerpt = try CatalogEngine().call(
                .init(op: "equation_crop", width: width, height: height), body: pixels
            )
            return result.crop
        }
    }

    public init(title: String, level: Int, page: Int, point: PDFPoint?) {
        self.kind = .section
        self.title = title
        self.level = level
        self.page = page
        self.point = point
        self.placement = .upper
        self.window = nil
    }

    /// Top-left fractions, with font size in PDF points. No text leaves the device.
    public struct Line: Sendable, Encodable {
        let text: String
        let font: String?
        let bold: Bool
        let size, x, y, width: Double

        public init(text: String, bold: Bool, size: Double, x: Double, y: Double, width: Double,
                    font: String? = nil) {
            self.text = text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
            self.bold = bold
            self.size = size
            self.x = x
            self.y = y
            self.width = width
            self.font = font
        }
    }

    public static func infer(page: Int, height: Double, lines: [Line], side: Side? = nil) throws -> [Self] {
        guard !lines.isEmpty else { return [] }
        return try CatalogEngine().call(.init(op: "landmarks", page: page, page_height: height, side: side),
                                        body: JSONEncoder().encode(lines))
    }
}
