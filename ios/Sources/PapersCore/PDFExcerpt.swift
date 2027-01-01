import Foundation

/// Only local, verified files associated with the current paper may be supplied.
/// Notes stay readable and editable even when an edition is no longer available.
public struct PDFExcerpt: Identifiable, Equatable, Sendable {
    public enum Side: String, Codable, Sendable { case source, translation, both }

    private struct File: Encodable {
        let sha256: String
        let task: String?
        let kind: PDFKind
        let first, last: Int

        init(_ file: PDFFile) {
            sha256 = file.source
            task = file.origin.task
            kind = file.origin.kind
            first = file.start
            last = file.end
        }
    }

    public let id, page: Int
    public let side: Side
    public let text: String
    public let point: PDFPoint?
    public let files: [PDFFile]

    public var translated: Bool { side == .translation }
    public var label: String {
        switch side {
        case .source: "原文第 \(page) 页"
        case .translation: "机器译文 · 原文第 \(page) 页"
        case .both: "双语对照 · 原文第 \(page) 页"
        }
    }

    public func localPage(in file: PDFFile) -> Int? {
        files.contains { $0.id == file.id } ? file.localPage(for: page) : nil
    }

    /// Reading and plain-text sharing only. Use the saved note to resolve links.
    public static func preview(_ note: String) -> String {
        guard note.contains("#"), note.contains("【"), let body = try? JSONEncoder().encode(note),
              let text: String = try? CatalogEngine().call(.init(op: "pdf_note_preview"), body: body)
        else { return note }
        return text
    }

    public static func passage(_ text: String, in file: PDFFile, page: Int, translated: Bool,
                               point: PDFPoint?) throws -> String {
        struct Passage: Encodable {
            let text: String
            let file: File
            let page: Int
            let side: Side
            let point: PDFPoint?
        }
        guard text.utf16.count <= 64_000 else { throw LibraryError.oversized }
        let request = Passage(text: text, file: File(file), page: page,
                              side: translated ? .translation : .source, point: point)
        return try CatalogEngine().call(.init(op: "pdf_passage"), body: JSONEncoder().encode(request))
    }

    public static func read(_ note: String, in files: [PDFFile]) throws -> [Self] {
        struct Library: Encodable {
            let note: String
            let files: [File]
        }
        struct Link: Decodable {
            let id, page: Int
            let side: Side
            let text: String
            let point: PDFPoint?
            let files: [Int]
        }
        guard !files.isEmpty, !note.isEmpty else { return [] }
        let body = try JSONEncoder().encode(Library(note: note, files: files.map(File.init)))
        let links: [Link] = try CatalogEngine().call(.init(op: "pdf_excerpts"), body: body)
        return try links.map { link in
            guard link.files.allSatisfy(files.indices.contains) else { throw LibraryError.invalid }
            return Self(id: link.id, page: link.page, side: link.side, text: link.text,
                        point: link.point, files: link.files.map { files[$0] })
        }
    }

    /// The display host supplies candidate centres on the selected page and side.
    public func uniqueMatch(_ matches: [PDFPoint]) throws -> Int? {
        struct Candidates: Encodable {
            let matches: [PDFPoint]
            let point: PDFPoint?
        }
        let data = try JSONEncoder().encode(Candidates(matches: matches, point: point))
        let index: Int = try CatalogEngine().call(.init(op: "pdf_excerpt_hit"), body: data)
        return matches.indices.contains(index) ? index : nil
    }
}
