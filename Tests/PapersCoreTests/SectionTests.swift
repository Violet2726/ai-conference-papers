import Testing
@testable import PapersCore

@Test func recoverTypesetHeadingsWithoutTurningTablesOrAffiliationsIntoSections() {
    func line(_ text: String, _ x: Double, _ y: Double, _ width: Double,
              size: Double = 11, bold: Bool = true) -> ReadingSection.Line {
        ReadingSection.Line(text: text, bold: bold, size: size, x: x, y: y, width: width)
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
    let found = ReadingSection.infer(page: 1, lines: lines)
    #expect(found.map(\.title) == ["Abstract", "4.3 How well do existing methods perform?", "B.1. Shared notation", "参考文献"])
    #expect(found.map(\.level) == [0, 1, 1, 0])
    #expect(found.dropFirst().first?.point?.y == 0.32)
    #expect(ReadingSection.infer(page: 2, lines: []).isEmpty)
}
