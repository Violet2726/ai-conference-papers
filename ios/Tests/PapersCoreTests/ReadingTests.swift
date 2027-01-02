import Foundation
#if canImport(CoreGraphics)
import CoreGraphics
#endif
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

@Test func smallSearchHitsReachBodySizeWithoutLeavingTheirEdition() {
    let screen = CGSize(width: 400, height: 740)
    for translated in [false, true] {
        let side = ReadingRegion.full.inSpread(translated: translated)
        for scale in [0.5, 1.0, 3.5] {
            // The view may already be panned and zoomed when a result is tapped.
            let page = CGRect(x: -73, y: 44, width: 1000 * scale, height: 700 * scale)
            for x in [side.x, side.x + 0.24, side.right - 0.02] {
                let hit = CGRect(x: page.minX + x * page.width, y: 75, width: 20 * scale, height: 8 * scale)
                let region = side.framing(hit, on: page, viewport: screen, lineHeight: hit.height, preferred: 20)
                #expect(region.x >= side.x && region.right <= side.right)
                #expect(region.x <= x + 0.000001 && region.right >= x + 0.019999)
                let factor = screen.width / ((region.right - region.x) * page.width)
                #expect(abs(hit.height * factor - 20) < 0.000001)
            }
        }
    }
}

@Test func framingAnExcerptKeepsBothEdgesAndWrappedLines() {
    let side = ReadingRegion.full.inSpread(translated: false)
    let page = CGRect(x: 0, y: 0, width: 1200, height: 800)
    let screen = CGSize(width: 700, height: 320)
    for hit in [CGRect(x: 90, y: 70, width: 440, height: 24),
                CGRect(x: 200, y: 40, width: 90, height: 190)] {
        let region = side.framing(hit, on: page, viewport: screen, lineHeight: 9, preferred: 44)
        let factor = screen.width / ((region.right - region.x) * page.width)
        #expect(region.x * page.width <= hit.minX && region.right * page.width >= hit.maxX)
        #expect(hit.width * factor < screen.width && hit.height * factor < screen.height)
    }
    let across = CGRect(x: 550, y: 210, width: 152, height: 11)
    let result = side.framing(across, on: page, viewport: screen, lineHeight: 11, preferred: 22)
    #expect(result.x * page.width < across.minX && result.right * page.width > across.maxX)
    #expect(side.framing(across, on: .zero, viewport: screen, lineHeight: 1, preferred: 22) == side)
    #expect(side.framing(across, on: page, viewport: screen, lineHeight: .nan, preferred: 22) == side)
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

@Test func draggingAcrossAColumnOrSpreadTracksTheVisibleText() {
    let columns = [
        ReadingRegion(part: .left, x: 0.05, y: 0.1, right: 0.51, bottom: 0.9),
        ReadingRegion(part: .right, x: 0.49, y: 0.1, right: 0.95, bottom: 0.9),
    ]
    let original = columns.map { $0.inSpread(translated: false) }
    let translated = columns.map { $0.inSpread(translated: true) }
    func view(_ x: Double, _ y: Double = 0.4, zoom: Double = 4, index: Int = 0) -> ReadingViewport {
        ReadingViewport(page: 2, point: PDFPoint(x: x, y: y), widthRatio: zoom, region: index)
    }
    #expect(view(0.38).translatedHalf == false)
    #expect(view(0.38).centeredRegion(in: original) == 1)
    #expect(view(0.65).translatedHalf == true)
    #expect(view(0.65).centeredRegion(in: original) == nil)
    #expect(view(0.65).centeredRegion(in: translated) == 0)
    #expect(view(0.88).centeredRegion(in: translated) == 1)
    #expect(view(0.88, 0.98).centeredRegion(in: translated) == nil)
    // Do not switch reading order over the padding shared by two columns.
    #expect(view(0.5, index: 1).centeredRegion(in: columns) == 1)
    #expect(view(0.5).translatedHalf == nil)
    #expect(view(0.49, zoom: 0.98).translatedHalf == nil)
    #expect(ReadingViewport(page: 3).translatedHalf == nil)
}

@Test func pdfMatchesUseOriginalUTF16OffsetsAcrossLineBreaksAndLigatures() throws {
    // Strings split across real lines on ACL 2023 short.133.
    let page = "🧠 Open-\ndomain re-\ntriever, signiﬁcant and typi-\ncally.\n检索\n增强。"
    func selected(_ term: String) throws -> [String] {
        try PDFTextSearch(term).matches(in: page, limit: 4).map { (page as NSString).substring(with: $0.range) }
    }
    #expect(try selected("retriever") == ["re-\ntriever"])
    #expect(try selected("open-domain") == ["Open-\ndomain"])
    #expect(try selected("significant") == ["signiﬁcant"])
    #expect(try selected("and typically") == ["and typi-\ncally"])
    #expect(try selected("检索增强") == ["检索\n增强"])
    #expect(try selected("🧠").first?.utf16.count == 2)
    #expect(try PDFTextSearch("x2").matches(in: "x²", limit: 1).isEmpty)
    #expect(try PDFTextSearch("alpha").matches(in: "alpha alpha alpha", limit: 2).count == 2)
    #expect(try PDFTextSearch(" ").matches(in: " ", limit: 1).isEmpty)
}

@Test func pdfPreviewsReadThroughWrapsButKeepThePrintedSelection() throws {
    let quote = "inter-\npretability. We analyze an alternative PMI-\nbased"
    let query = "interpretability. We analyze an alternative PMI-based"
    let page = "🧠 A useful example of a method for testing and measuring " + quote + " metric"
    let results = try PDFTextSearch(query).matches(in: page, limit: 3)
    let first = try #require(results.first)
    #expect(results.count == 1)
    #expect(first.snippet.hit == query)
    #expect(first.snippet.before.hasPrefix("…"))
    #expect(first.snippet.before.hasSuffix("measuring "))
    #expect(first.snippet.after == " metric")
    #expect((page as NSString).substring(with: first.range) == quote)
    let wrapped = "Open-\ndomain systems typi-\ncally search 检\n索."
    let hit = try #require(PDFTextSearch("typically").matches(in: wrapped, limit: 1).first)
    #expect(hit.snippet.before == "Open-domain systems ")
    #expect(hit.snippet.hit == "typically")
    #expect(hit.snippet.after == " search 检索.")
    #expect(try PDFTextSearch("检索").matches(in: wrapped, limit: 1).first?.snippet.hit == "检索")

    let line = "The re-\ntriever uses 👩🏾‍🔬 and another retriever"
    let full = try #require(PDFTextSearch("👩").matches(in: line, limit: 1).first)
    #expect(full.snippet.before == "The retriever uses ")
    #expect(full.snippet.hit == "👩🏾‍🔬")
    #expect((line as NSString).substring(with: full.range) == "👩🏾‍🔬")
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
@Test func partialEditionsMapSourcePagesWithoutTransferringAnUnrelatedPosition() throws {
    let source = String(repeating: "a", count: 64)
    let article = "acl-2025-long.502"
    let job = UUID().uuidString
    func file(_ kind: PDFKind, _ paper: String?, digest: String) -> PDFFile {
        let original = kind == .original
        return PDFFile(origin: .init(title: "Study", paper: paper, kind: kind, task: original ? nil : job,
                                     hash: original ? nil : source, first: original ? nil : 4, last: original ? nil : 7),
                       digest: digest, pages: original ? 16 : 4, bytes: 12, added: .now)
    }
    let original = file(.original, article, digest: source)
    let translation = file(.monolingual, article, digest: String(repeating: "b", count: 64))
    let spread = file(.bilingual, article, digest: String(repeating: "c", count: 64))
    for page in 1...4 {
        #expect(translation.sourcePage(for: page) == page + 3)
        #expect(spread.localPage(for: page + 3) == page)
        #expect(original.localPage(for: page) == page)
    }
    #expect(spread.localPage(for: 3) == nil)
    #expect(spread.localPage(for: 8) == nil)
    let input = ReadingViewport(page: 5, point: PDFPoint(x: 0.32, y: 0.67), widthRatio: 1.7, region: 1)
    let partial = try #require(translation.position(from: original, viewport: input, translated: false))
    #expect(partial.page == 2 && partial.point == input.point && partial.region == nil)
    let both = try #require(spread.position(from: translation, viewport: partial, translated: true))
    #expect(both.page == 2 && both.point == PDFPoint(x: 0.66, y: 0.67) && both.widthRatio == 3.4)
    let back = try #require(original.position(from: spread, viewport: both, translated: true))
    #expect(back.page == 5 && abs((back.point?.x ?? 0) - 0.32) < 0.00001)
    #expect(back.widthRatio == 1.7 && back.point?.y == 0.67)
    #expect(spread.position(from: translation, viewport: .init(page: 1), translated: true)?.point?.x == 0.75)
    for page in [1, 3, 8, 16] {
        #expect(translation.position(from: original, viewport: .init(page: page), translated: false) == nil)
    }
    let other = file(.original, article, digest: String(repeating: "d", count: 64))
    let differentPaper = file(.original, "acl-2023-short.44", digest: source)
    #expect(translation.position(from: differentPaper, viewport: input, translated: false) == nil)
    #expect(translation.position(from: other, viewport: input, translated: false) == nil)
    #expect(translation.position(from: file(.original, nil, digest: source), viewport: input, translated: false) == partial)
}
