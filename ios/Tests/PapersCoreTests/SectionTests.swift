import Foundation
import Testing
@testable import PapersCore

@Test func recoverTypesetHeadingsWithoutTurningTablesOrAffiliationsIntoSections() throws {
    func line(_ text: String, _ x: Double, _ y: Double, _ width: Double,
              size: Double = 11, bold: Bool = true) -> ReadingLandmark.Line {
        ReadingLandmark.Line(text: text, bold: bold, size: size, x: x, y: y, width: width)
    }
    let lines = [
        line("4 Research Institute", 0.28, 0.15, 0.35, size: 12),
        line("Abstract", 0.18, 0.2, 0.1),
        line("This text is the body, set in regular type.", 0.12, 0.25, 0.36, bold: false),
        line("4.3", 0.12, 0.32, 0.03),
        line("How well do existing methods", 0.17, 0.32, 0.31),
        line("perform?", 0.17, 0.336, 0.1),
        line("Numbers in prose are not enough.", 0.12, 0.36, 0.32, bold: false),
        line("6 Entries in Table 2", 0.12, 0.375, 0.23, bold: false),
        line("3.4", 0.12, 0.39, 0.03),
        line("An unrelated caption in another column", 0.54, 0.39, 0.29),
        line("B.1. Shared notation", 0.52, 0.52, 0.23),
        line("54.7", 0.52, 0.6, 0.03),
        line("76.4", 0.58, 0.6, 0.03),
        line("参考文献", 0.52, 0.7, 0.15, size: 12, bold: false),
    ]
    let found = try ReadingLandmark.infer(page: 1, height: 792, lines: lines)
    #expect(found.map(\.title) == ["Abstract", "4.3 How well do existing methods perform?", "B.1. Shared notation", "参考文献"])
    #expect(found.map(\.level) == [0, 1, 1, 0])
    #expect(found.dropFirst().first?.point?.y == 0.32)
    #expect(try ReadingLandmark.infer(page: 2, height: 792, lines: []).isEmpty)
}
@Test func landmarksUseThePrintedLabelAndOnlyOneSideOfABilingualPage() throws {
    func run(_ text: String, _ x: Double, _ y: Double, _ width: Double) -> ReadingLandmark.Line {
        .init(text: text, bold: false, size: 10, x: x, y: y, width: width)
    }
    let lines = [
        run("Figure 1: Results", 0.09, 0.27, 0.14),
        run("图 1：实验结果", 0.59, 0.29, 0.12),
        run("x = 4", 0.60, 0.40, 0.06), run("(5)", 0.727, 0.40, 0.013),
        run("(5)", 0.227, 0.40, 0.013),
        run("Table", 0.76, 0.57, 0.02), run("2: Ablation", 0.786, 0.57, 0.09),
    ]
    let left = try ReadingLandmark.infer(page: 4, height: 800, lines: lines, side: .left)
    let right = try ReadingLandmark.infer(page: 4, height: 800, lines: lines, side: .right)
    #expect(left.map(\.title) == ["Figure 1: Results"])
    #expect(right.map(\.kind) == [.figure, .equation, .table])
    #expect(right.map(\.title) == ["图 1：实验结果", "(5)", "Table 2: Ablation"])
    #expect(right.map(\.placement) == [.lower, .middle, .middle])
    #expect(right.allSatisfy { $0.page == 4 && ($0.point?.x ?? 0) > 0.5 })
    #expect((0.727...0.74).contains(try #require(right[1].point).x))
    let window = try #require(right[1].window)
    #expect(window.x >= 0.5 && window.x + window.width <= 0.75)
    #expect(right[2].window == nil)
    let height = Int((window.height * 800).rounded())
    let label = Int(((0.40 - window.y) * 800).rounded())
    var image = Data(repeating: 255, count: 240 * height * 4)
    #expect(try window.crop(image, width: 240, height: height) == nil)
    for row in label..<(label + 12) {
        image.resetBytes(in: (row * 240 + 24) * 4..<(row * 240 + 228) * 4)
    }
    let result = try window.crop(image, width: 240, height: height)
    let ink = try #require(result)
    #expect(ink.x < 24 && ink.y < label && ink.x + ink.width > 228 && ink.y + ink.height > label + 12)
}
