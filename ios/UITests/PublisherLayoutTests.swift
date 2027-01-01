import CryptoKit
import PDFKit
import PapersCore
import UIKit
import XCTest

@MainActor
final class PublisherLayoutTests: XCTestCase {
    // The publisher's 10-page LI-RAGE, read through the same PDFKit and
    // Core Graphics paths as the app. Keep diagnostic output strictly
    // limited to this identified public source.
    func testPrintedDestinations() async throws {
        let source = try XCTUnwrap(URL(string: "https://aclanthology.org/2023.acl-short.133.pdf"))
        let (data, _) = try await URLSession.shared.data(from: source)
        let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        guard digest == "d4e9e7ebb223af1fcdb4933e9a177e62a304647576984bcba6615bd6212b2358" else {
            XCTFail("The publisher response does not match the reviewed article")
            return
        }
        struct Sheet: Encodable {
            let page: Int
            let height: Double
            let lines: [ReadingLandmark.Line]
            let destinations: [String]
        }
        struct Review: Encodable {
            let source: URL
            let credit = "LI-RAGE, Lin et al. (ACL 2023). © Association for Computational Linguistics. " +
                "Extracted text positions and formula excerpts. https://creativecommons.org/licenses/by/4.0/"
            let pages: [Sheet]
        }
        let pdf = try XCTUnwrap(PDFDocument(data: data))
        XCTAssertEqual(pdf.pageCount, 10)
        try checkLocalCopy(data, digest: digest, pages: pdf.pageCount)
        let provider = try XCTUnwrap(CGDataProvider(data: data as CFData))
        let drawing = try XCTUnwrap(CGPDFDocument(provider))
        try comparePageAccess(data, count: pdf.pageCount)
        var sheets = [Sheet]()
        var equations = [ReadingLandmark]()
        var tables = [ReadingLandmark]()
        var sections = [ReadingLandmark]()
        for index in 0..<pdf.pageCount {
            try autoreleasepool {
                let page = try XCTUnwrap(pdf.page(at: index))
                let lines = ReadingLandmark.printedLines(on: page)
                let height = page.bounds(for: .cropBox).height
                let marks = try ReadingLandmark.infer(page: index + 1, height: height, lines: lines)
                sheets.append(.init(page: index + 1, height: height, lines: lines,
                                    destinations: marks.map(\.title)))
                equations += marks.filter { $0.kind == .equation }
                tables += marks.filter { $0.kind == .table }
                sections += marks.filter { $0.kind == .section }
            }
        }
        let report = try JSONEncoder().encode(Review(source: source, pages: sheets))
        let attachment = XCTAttachment(data: report, uniformTypeIdentifier: "public.json")
        attachment.name = "Publisher layout"
        attachment.lifetime = .keepAlways
        add(attachment)
        let printed: [(page: Int, x: Double, y: Double)] = [
            (2, 0.872, 0.292), (2, 0.872, 0.397), (2, 0.872, 0.650), (2, 0.872, 0.791),
            (3, 0.476, 0.179), (3, 0.476, 0.265), (3, 0.476, 0.438)
        ]
        XCTAssertEqual(equations.map(\.title), (1...7).map { "(\($0))" })
        XCTAssertEqual(tables.map(\.page), [4, 4, 7, 7, 7, 8, 8])
        let numbered = sections.compactMap { $0.title.split(separator: " ").first.map(String.init) }
        XCTAssertEqual(numbered, ["Abstract", "1", "2", "3", "3.1", "3.2", "3.3", "3.4", "4", "5",
                                  "5.1", "5.2", "6", "7", "References", "A", "B", "C", "D", "D.1", "D.2", "D.3"])
        XCTAssertEqual(sections.filter { $0.level == 1 }.map(\.page), [2, 2, 3, 3, 4, 5, 8, 8, 8])
        XCTAssertEqual(tables.map { $0.title.split(separator: ":").first.map(String.init) ?? "" },
                       (1...7).map { "Table \($0)" })
        continueAfterFailure = true
        for (i, target) in printed.enumerated() {
            guard let mark = equations.first(where: { $0.title == "(\(i + 1))" }) else { continue }
            XCTAssertEqual(mark.page, target.page)
            XCTAssertEqual(mark.point?.x ?? 0, target.x, accuracy: 0.02)
            XCTAssertEqual(mark.point?.y ?? 0, target.y, accuracy: 0.02)
            let window = try XCTUnwrap(mark.window, "Missing print coordinates for \(mark.title)")
            let page = try XCTUnwrap(drawing.page(at: mark.page))
            guard let image = try ReadingLandmark.thumbnail(of: page, pixels: 1024, equation: window) else {
                if let raw = try ReadingLandmark.printedRegion(of: page, pixels: 1024, equation: window) {
                    let sample = XCTAttachment(image: UIImage(cgImage: raw))
                    sample.name = "LI-RAGE window \(i + 1)"
                    sample.lifetime = .keepAlways
                    add(sample)
                }
                XCTFail("Missing printed formula \(mark.title)")
                continue
            }
            let preview = XCTAttachment(image: UIImage(cgImage: image))
            preview.name = "LI-RAGE equation \(i + 1)"
            preview.lifetime = .keepAlways
            add(preview)
        }
    }

    private func checkLocalCopy(_ data: Data, digest: String, pages: Int) throws {
        let url = URL.temporaryDirectory.appending(path: UUID().uuidString + ".pdf")
        defer { try? FileManager.default.removeItem(at: url) }
        let file = PDFFile(origin: .init(title: "LI-RAGE"), digest: digest,
                           pages: pages, bytes: data.count, added: Date())
        try data.write(to: url)
        try file.verifyContents(at: url)
        // A PDFKit-readable copy of the same length and page count can still
        // be a different edition. Alter a byte in the binary marker comment.
        var changed = data
        let marker = try XCTUnwrap(changed.firstIndex(where: { $0 > 128 }))
        changed[marker] ^= 1
        try changed.write(to: url)
        XCTAssertEqual(PDFDocument(url: url)?.pageCount, pages)
        XCTAssertThrowsError(try file.verifyContents(at: url)) { error in
            XCTAssertEqual(error as? PDFError, .changed)
        }
    }

    // Scroll the real article in reverse order and compare every page with a
    // fresh file read. A reused renderer must never carry ink between pages.
    private func comparePageAccess(_ data: Data, count: Int) throws {
        let url = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString + ".pdf")
        try data.write(to: url)
        defer { try? FileManager.default.removeItem(at: url) }

        func draw(_ index: Int, using document: CGPDFDocument) throws -> SHA256.Digest {
            try autoreleasepool {
                let page = try XCTUnwrap(document.page(at: index))
                let image = try XCTUnwrap(ReadingLandmark.thumbnail(of: page, pixels: 336))
                let bytes = try XCTUnwrap(image.dataProvider?.data) as Data
                // Skip the undefined X byte of RGBX.
                var visible = bytes
                visible.withUnsafeMutableBytes { (raw: UnsafeMutableRawBufferPointer) in
                    for offset in stride(from: 3, to: raw.count, by: 4) { raw[offset] = 0 }
                }
                return SHA256.hash(data: visible)
            }
        }

        var signatures = [Int: SHA256.Digest]()
        let start = ContinuousClock.now
        for index in 1...count {
            let file = try XCTUnwrap(CGPDFDocument(url as CFURL))
            signatures[index] = try draw(index, using: file)
        }
        let middle = ContinuousClock.now
        let file = try XCTUnwrap(CGPDFDocument(url as CFURL))
        for index in (1...count).reversed() {
            let signature = try draw(index, using: file)
            XCTAssertEqual(signature, signatures[index], "Preview changed on page \(index)")
        }
        let elapsed = middle.duration(to: .now)
        let report = XCTAttachment(string: "\(count) pages\nReopened: \(start.duration(to: middle))\nShared: \(elapsed)")
        report.name = "Publisher thumbnail timings"
        report.lifetime = .keepAlways
        add(report)
    }
}
