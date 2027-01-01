import Foundation

/// One small, portable index next to content-addressed PDFs. It contains no
/// grants, local paths, account identifiers, secrets or cloud task payloads.
public enum PDFBackup {
    public static let filename = "Papers-PDF.json"
    public static let byteLimit = 32 << 20
    public static let maxFileBytes = 256 << 20
    private struct Index: Codable {
        let format: String
        let files: [PDFFile]
    }

    public static func validate(_ files: [PDFFile]) throws {
        var ids = Set<String>()
        var counts = [String: (Int, Int)]()
        for file in files {
            let origin = file.origin
            guard file.digest.isDigest, file.source.isDigest, ids.insert(file.id).inserted,
                  !origin.title.trimmed.isEmpty, origin.title.utf16.count <= 64_000,
                  origin.paper.map(isPaperID) ?? true,
                  (1...maxFileBytes).contains(file.bytes), (1...Int(Int32.max)).contains(file.pages),
                  (1...file.pages).contains(file.page), (1...Int(Int32.max)).contains(file.start),
                  (0...9_007_199_254_740_991).contains(file.visited),
                  (file.x == nil) == (file.y == nil),
                  (0...1).contains(file.x ?? 0), (0...1).contains(file.y ?? 0),
                  (0.92...12).contains(file.widthRatio ?? 1), (file.region ?? 0) >= 0,
                  file.added.timeIntervalSinceReferenceDate.isFinite else { throw LibraryError.invalid }
            if let same = counts[file.digest], same != (file.bytes, file.pages) { throw LibraryError.invalid }
            counts[file.digest] = (file.bytes, file.pages)
            if origin.kind == .original {
                guard origin.task == nil, file.source == file.digest, origin.first == nil, origin.last == nil,
                      origin.review == nil
                else { throw LibraryError.invalid }
            } else {
                guard let task = origin.task, UUID(uuidString: task) != nil, origin.hash != nil,
                      (origin.first == nil) == (origin.last == nil),
                      origin.last == nil || origin.last == file.end else { throw LibraryError.invalid }
                if let report = origin.review {
                    guard report.page_mapping.count == file.pages, report == report.offline else { throw LibraryError.invalid }
                    do { try report.check(summary: false, start: file.start, end: file.end) }
                    catch { throw LibraryError.invalid }
                }
            }
        }
    }

    public static func export(_ files: [PDFFile]) throws -> Data {
        try validate(files)
        let data = try JSONEncoder().encode(Index(format: "papers-pdf-1", files: files))
        guard data.count <= byteLimit else { throw LibraryError.invalid }
        return data
    }

    public static func read(_ data: Data) throws -> [PDFFile] {
        guard data.count <= byteLimit else { throw LibraryError.invalid }
        let index = try JSONDecoder().decode(Index.self, from: data)
        guard index.format == "papers-pdf-1" else { throw LibraryError.invalid }
        try validate(index.files)
        return index.files
    }
}
