import Foundation
import Testing
@testable import PapersCore

private func file(_ kind: PDFKind, _ range: ClosedRange<Int>, task: String = "edition-a",
                  last: String = "a") -> PDFFile {
    let source = String(repeating: "a", count: 63) + last
    let origin = PDFFile.Origin(title: "TableQA", kind: kind, task: kind == .original ? nil : task,
                                hash: source, first: range.lowerBound, last: range.upperBound)
    return PDFFile(origin: origin, digest: kind == .original ? source : String(repeating: "b", count: 64),
                   pages: range.count, bytes: 4096, added: .now)
}

@Test func plainTextExcerptsRetainSourceNumbersAcrossWebEditsAndPartialTranslations() throws {
    let original = file(.original, 1...12)
    let translated = file(.monolingual, 12...12)
    let spread = file(.bilingual, 9...14)
    let files = [original, translated, spread, file(.bilingual, 1...11)]
    let note = [
        "我的笔记", "〔原文第 -4 页〕\n手写内容", "〔原文第 1 页〕\ntypi-\ncally", "〔译文第 3 页〕",
        "〔原文摘要〕\nTableQA", "〔译文第 12 页〕\n表格检索", "〔原文第 999999999999999999999 页〕\n越界"
    ].joined(separator: "\n\n")
    let anchors = try PDFExcerpt.read(note.replacingOccurrences(of: "\n", with: "\r\n"), in: files)
    try #require(anchors.count == 2)
    #expect(anchors[0].page == 1)
    #expect(anchors[0].text == "typi-\ncally")
    #expect(anchors[1].label == "机器译文 · 原文第 12 页")
    #expect(anchors[1].text == "表格检索")
    #expect(anchors[0].files == [original, files[3]])
    #expect(anchors[1].files == [translated, spread])
    #expect(anchors[1].localPage(in: spread) == 4)
    #expect(anchors[1].localPage(in: original) == nil)
    #expect(try anchors[0].uniqueMatch([.init(x: 0.1, y: 0.2), .init(x: 0.8, y: 0.5)]) == nil)
}

@Test func formulaNotesKeepSelectionsSeparateFromTheStoredLocator() throws {
    let source = file(.original, 1...8)
    let expression = #"$\sum_{i=1}^{n} x_i$"#
    let passage = "Cafe\u{301} " + expression
    let stamped = try PDFExcerpt.passage(passage, in: source, page: 3, translated: false, point: nil)
    let saved = "📐 " + expression + "\n\n" + stamped
    let reading = try MathText(PDFExcerpt.preview(saved))
    #expect(reading.formulas.map(\.literal) == [expression, expression])
    let layout = reading.projection(attachments: [0, 1])
    let quote = try #require(layout.quote(NSRange(location: 0, length: layout.length)))
    let expected = "📐 " + expression + "\n\n【原文第 3 页】\n“" + passage + "”"
    #expect(quote.utf8.elementsEqual(expected.utf8))
    let links = try PDFExcerpt.read(saved, in: [source])
    #expect(links.map(\.text) == [passage])
}

@Test func stampedPassagesRoundTripAcrossLanguagesAndDisambiguateRepeatedWords() throws {
    let mono = file(.monolingual, 12...16)
    let pair = file(.bilingual, 12...16)
    let later = file(.bilingual, 12...16, task: "edition-b")
    let original = file(.original, 1...24)
    let copies = [mono, pair, later, original, file(.bilingual, 12...16, last: "b")]
    let point = PDFPoint(x: 0.25, y: 0.5)
    let text = try PDFExcerpt.passage("表格检索 𝛼", in: pair, page: 12, translated: true, point: point)
    #expect(text == "【机器译文 · #T40804c3e3ff23cba550de624 · 原文第 12 页】\n“表格检索 𝛼”")
    let other = "【Preprint arXiv 2401.12345v2 · #S4080ff5377aa0be01b467ef3/2 · Source p. 12】\n“typi-\ncally”"
    let reading = PDFExcerpt.preview(text + "\n\n" + other)
    #expect(reading == "【机器译文 · 原文第 12 页】\n“表格检索 𝛼”\n\n【Preprint arXiv 2401.12345v2 · Source p. 12】\n“typi-\ncally”")
    #expect(try PDFExcerpt.read(reading, in: copies).isEmpty)
    let saved = try PDFExcerpt.read(text + "\n\n" + other, in: copies)
    try #require(saved.count == 2)
    #expect(saved[0].files == [mono, pair])
    #expect(saved[0].localPage(in: later) == nil)
    #expect(saved[0].localPage(in: pair) == 1)
    #expect(saved[1].files == [pair, later, original])
    #expect(saved[1].text == "typi-\ncally")
    #expect(try saved[1].uniqueMatch([.init(x: 0.3, y: 0.1), point]) == 1)
    #expect(try saved[1].uniqueMatch([point, point]) == nil)
    #expect(try PDFExcerpt.read(text.replacingOccurrences(of: "𝛼", with: "a"), in: copies).isEmpty)
    #expect(throws: (any Error).self) {
        try PDFExcerpt.passage("text", in: mono, page: 12, translated: false, point: nil)
    }
}
