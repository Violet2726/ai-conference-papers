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

@Test func readStaggeredColumnsAroundSpanningTableWithoutStoppingAtFolio() {
    let width = 432, height = 560
    var pixels = [UInt8](repeating: 255, count: width * height)
    func fill(_ columns: Range<Int>, _ rows: Range<Int>) {
        for row in rows {
            for x in columns { pixels[row * width + x] = 0 }
        }
    }
    for start in [54, 325] {
        for y in stride(from: start, to: start + 160, by: 8) {
            fill(38..<207, y..<y+5)
            fill(226..<395, y+4..<y+9)
        }
    }
    fill(38..<395, 226..<307)
    fill(208..<224, 514..<521)
    let regions = ReadingLayout.regions(gray: pixels, width: width, height: height, characters: 3400)
    #expect(regions.map(\.part) == [.left, .right, .span, .left, .right])
    #expect(regions.contains { $0.part == .span && $0.x < 0.1 && $0.right > 0.9 })
}

@Test func alignedPicturesAboveSingleColumnTextStayTogether() {
    let width = 432, height = 560
    var pixels = [UInt8](repeating: 255, count: width * height)
    for y in 45..<180 {
        let offset = y % 65
        if offset >= 39 && offset % 5 >= 2 { continue }
        for x in 48..<384 where x < 204 || x > 224 { pixels[y * width + x] = 80 }
    }
    for y in 194..<500 where y % 8 < 5 {
        for x in 48..<384 { pixels[y * width + x] = 40 }
    }
    #expect(ReadingLayout.regions(gray: pixels, width: width, height: height, characters: 2600) == [.full])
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

@Test func jumpHistoryRestoresColumnZoomAndDropsSupersededBranch() {
    var trail = ReadingTrail()
    let first = ReadingViewport(page: 2, point: PDFPoint(x: 0.75, y: 0.615), widthRatio: 2.64, region: 1)
    let second = ReadingViewport(page: 1, point: PDFPoint(x: 0.3, y: 0.8))
    let third = ReadingViewport(page: 6)
    trail.leave(first)
    trail.leave(first)
    trail.leave(second)
    #expect(trail.back(from: third) == second)
    #expect(trail.back(from: second) == first)
    #expect(!trail.canReturn)
    #expect(trail.canAdvance)
    #expect(trail.forward(from: first) == second)
    trail.leave(second)
    #expect(!trail.canAdvance)
    #expect(trail.back(from: second) == first)
    #expect(trail.back(from: first) == nil)
    for n in 1...100 { trail.leave(.init(page: n)) }
    var points = [Int]()
    while let last = trail.back(from: third) { points.append(last.page) }
    #expect(points == Array((69...100).reversed()))
}
