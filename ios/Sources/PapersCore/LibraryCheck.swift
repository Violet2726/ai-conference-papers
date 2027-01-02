import Foundation

/// A user-selected comparison point in the current library. Only per-section
/// totals and digests are kept. No row, title, note or file path is recorded.
public struct LibraryCheck: Codable, Sendable, Equatable {
    public enum Category: String, Codable, CaseIterable, Sendable {
        case bookmarks, notes, read, searches, translations, positions, files
    }

    public struct Section: Codable, Equatable, Identifiable, Sendable {
        public let id: Category
        public let count: Int
        let digest: String
    }

    public let version: String
    public let date: Date
    public let sections: [Section]

    public func section(_ id: Category) -> Section? { sections.first { $0.id == id } }

    var valid: Bool {
        sections.map(\.id) == Category.allCases &&
            sections.allSatisfy { $0.count >= 0 && $0.digest.isDigest } &&
            !version.isEmpty && date.timeIntervalSinceReferenceDate.isFinite
    }

    /// Include identities, not just counts. Opening a paper, exchanging sync
    /// receipts, or reordering tags does not change a saved note or bookmark.
    @concurrent
    public static func make(version: String, library: LibrarySnapshot, files: [PDFFile]) async throws -> Self {
        try PDFBackup.validate(files)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        var hashes = [Category: [String]]()
        func add(_ kind: Category, _ value: some Encodable) throws {
            try Task.checkCancellation()
            hashes[kind, default: []].append(fingerprint(try encoder.encode(value)))
        }
        for entry in library.entries.values {
            try Task.checkCancellation()
            if entry.saved != 0 || !(entry.tags ?? []).isEmpty {
                try add(.bookmarks, [entry.id, entry.saved != 0 ? "1" : "0"] + (entry.tags ?? []).sorted().map(\.text))
            }
            if !entry.note.isEmpty { try add(.notes, [entry.id, entry.note]) }
            if entry.read { try add(.read, entry.id) }
            if let position = entry.position {
                try add(.positions, ["article", entry.id, position.snapshot, position.section, String(position.ratio)])
            }
            if let position = entry.pdfPosition {
                for part in [position] + (position.others ?? []) {
                    try add(.positions, ["source", entry.id, part.key, String(part.page),
                                          fingerprint(try encoder.encode(part.copy))])
                }
            }
        }
        for saved in library.queries where saved.pinned { try add(.searches, saved.id) }
        for item in library.translations { try add(.translations, item) }
        for file in files {
            try add(.files, [file.id, file.source, String(file.start), String(file.end), String(file.bytes)])
            if file.visited > 0 {
                let point = try encoder.encode(file.point)
                try add(.positions, ["file", file.id, String(file.page), fingerprint(point),
                                     String(file.region ?? -1), String(file.widthRatio ?? 0)])
            }
        }
        let totals = Category.allCases.map { key in
            let rows = hashes[key] ?? []
            // Each SHA-256 has a fixed 64-byte hexadecimal encoding.
            return Section(id: key, count: rows.count, digest: fingerprint(Data(rows.sorted().joined().utf8)))
        }
        return Self(version: version, date: Date(), sections: totals)
    }
}
