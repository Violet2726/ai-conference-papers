import Foundation
import Testing
@testable import PapersCore

@Test func plainTextExcerptsRetainSourceNumbersAcrossWebEditsAndPartialTranslations() throws {
    let original = PDFExcerpt.passage("typi-\ncally", page: 1, translated: false)
    let translated = PDFExcerpt.passage("表格检索", page: 12, translated: true)
    let note = [
        "我的笔记", "〔原文第 -4 页〕\n手写内容", original, "〔译文第 3 页〕",
        PDFExcerpt.passage("TableQA", page: nil, translated: false), translated,
        "〔原文第 999999999999999999999 页〕\n越界"
    ].joined(separator: "\n\n")
    let anchors = PDFExcerpt.read(note.replacingOccurrences(of: "\n", with: "\r\n"))
    try #require(anchors.count == 2)
    #expect(anchors[0].page == 1)
    #expect(anchors[0].text == "typi-\ncally")
    #expect(anchors[1].label == "译文第 12 页")
    #expect(anchors[1].text == "表格检索")
    func file(_ kind: PDFKind, _ range: ClosedRange<Int>) -> PDFFile {
        PDFFile(origin: .init(title: "TableQA", kind: kind, first: range.lowerBound, last: range.upperBound),
                digest: String(repeating: "a", count: 64), pages: range.count, bytes: 4096, added: .now)
    }
    #expect(anchors[0].accepts(file(.original, 1...12)))
    #expect(!anchors[0].accepts(file(.monolingual, 1...12)))
    #expect(!anchors[1].accepts(file(.original, 1...12)))
    #expect(!anchors[1].accepts(file(.bilingual, 1...11)))
    #expect(anchors[1].accepts(file(.bilingual, 9...14)))
    #expect(anchors[1].localPage(in: file(.bilingual, 9...14)) == 4)
    #expect(anchors[1].accepts(file(.monolingual, 12...12)))
}
