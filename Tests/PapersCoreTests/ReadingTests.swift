import Foundation
import Testing
@testable import PapersCore

@Test func preservesSpreadAndSourceCoordinates() {
    let center = PDFPoint(x: 0.27, y: 0.62)
    let translated = center.mirrored(fromSpread: false)
    #expect(abs(translated.x - 0.635) < 0.000001)
    #expect(abs(translated.mirrored(fromSpread: true).x - center.x) < 0.000001)
    #expect(ReadingRegion.full.inSpread(translated: true).contains(translated))
    #expect(!ReadingRegion.full.inSpread(translated: false).contains(translated))
    #expect(ReadingLayout.regions(gray: [], width: 432, height: 612, characters: 400) == [.full])
}

@Test func splitOnlyAtSustainedGutter() {
    let w = 432, h = 612
    var data = [UInt8](repeating: 255, count: w*h)
    func fill(_ range: Range<Int>, _ rows: Range<Int>) {
        for row in rows {
            for x in range { data[row*w + x] = 30 }
        }
    }
    fill(80..<360, 24..<40)
    for y in stride(from: 61, to: 420, by: 8) {
        fill(50..<208, y..<y+5)
        fill(225..<385, y..<y+5)
    }
    fill(50..<385, 450..<560)
    let regions = ReadingLayout.regions(gray: data, width: w, height: h, characters: 4300)
    #expect(regions.map(\.part) == [.span, .left, .right, .span])
    #expect(ReadingLayout.regions(gray: data, width: w, height: h, characters: 10) == [.full])
    for y in stride(from: 61, to: 420, by: 8) { fill(195..<249, y..<y+4) }
    #expect(ReadingLayout.regions(gray: data, width: w, height: h, characters: 4300) == [.full])
}

@Test func viewportsFollowTheSourcePageThroughBilingualAndPartialFiles() {
    let original = ReadingViewport(page: 12, point: PDFPoint(x: 0.72, y: 0.33), widthRatio: 2.42, region: 1)
    let left = original.mapped(to: 3, fromSpread: false, toSpread: true, translated: false)
    let right = original.mapped(to: 3, fromSpread: false, toSpread: true, translated: true)
    #expect(left.point == PDFPoint(x: 0.36, y: 0.33))
    #expect(left.widthRatio == 4.84)
    #expect(right.point == PDFPoint(x: 0.86, y: 0.33))
    #expect(right.region == nil)
    let single = right.mapped(to: 12, fromSpread: true, toSpread: false, translated: true)
    #expect(!single.near(original))
    #expect(single.near(ReadingViewport(page: 12, point: PDFPoint(x: 0.721, y: 0.33), widthRatio: 2.42)))
    #expect(!single.near(ReadingViewport(page: 12, point: PDFPoint(x: 0.72, y: 0.33), widthRatio: 1.0)))
    #expect(ReadingViewport(page: 1, widthRatio: .infinity, region: -1) == ReadingViewport(page: 1))
    #expect(ReadingViewport(page: 1, widthRatio: 19).widthRatio == 12)
}

@Test func pdfMatchesUseOriginalUTF16OffsetsAcrossLineBreaksAndLigatures() {
    // Strings split across real lines on ACL 2023 short.133.
    let page = "🧠 Open-\ndomain re-\ntriever, signiﬁcant and typi-\ncally.\n检索\n增强。"
    func selected(_ term: String) -> [String] {
        PDFTextSearch(term).ranges(in: page, limit: 4).map { (page as NSString).substring(with: $0) }
    }
    #expect(selected("retriever") == ["re-\ntriever"])
    #expect(selected("open-domain") == ["Open-\ndomain"])
    #expect(selected("significant") == ["signiﬁcant"])
    #expect(selected("and typically") == ["and typi-\ncally"])
    #expect(selected("检索增强") == ["检索\n增强"])
    #expect(selected("🧠").first?.utf16.count == 2)
    #expect(PDFTextSearch("x2").ranges(in: "x²", limit: 1).isEmpty)
    #expect(PDFTextSearch("alpha").ranges(in: "alpha alpha alpha", limit: 2).count == 2)
    #expect(PDFTextSearch(" ").ranges(in: " ", limit: 1).isEmpty)
}
