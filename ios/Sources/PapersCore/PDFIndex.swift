import Foundation
#if canImport(Darwin)
import Darwin
#else
import Glibc
#endif

/// Device-only rows in the same protected transaction as the library cursor.
/// File bytes stay content-addressed on disk. No position or review is duplicated
/// in a second manifest. Only LibraryStore accesses this index.
final class PDFIndex {
    private let directory: URL
    private let db: PrivateDatabase
    private let encoder = JSONEncoder()
    private let decoder = JSONDecoder()
    private var checkedLegacy = false
    private var cached: [PDFFile]?

    init(directory: URL, db: PrivateDatabase) {
        self.directory = directory
        self.db = db
    }

    private func key(_ file: PDFFile) -> String { "local/pdf/" + file.id }
    private func url(_ file: PDFFile) -> URL { directory.appending(path: file.digest + ".pdf") }

    /// Before the first file edit or sync, import the old protected index
    /// in full. A kill between commit and unlink can only repeat the import
    /// of identical rows. Never replace a different record or delete evidence
    /// when decoding, validation, the transaction or the unlink fails.
    func migrate() throws {
        guard !checkedLegacy else { return }
        let index = directory.appending(path: "index.json")
        let manager = FileManager.default
        if manager.fileExists(atPath: index.path) {
            let files = try decoder.decode([PDFFile].self, from: Data(contentsOf: index))
            try PDFBackup.validate(files)
            try db.transaction {
                for file in files {
                    if let existing = try db.get(key(file)) {
                        guard try decoder.decode(PDFFile.self, from: existing) == file else { throw LibraryError.invalid }
                    } else {
                        try db.put(key(file), encoder.encode(file))
                    }
                }
            }
            try manager.removeItem(at: index)
        }
        checkedLegacy = true
    }

    func invalidate() { cached = nil }

    func list() throws -> [PDFFile] {
        if let cached { return cached }
        try migrate()
        var rows = [PDFFile]()
        try db.scan("WHERE slot GLOB 'local/pdf/*'") { slot, data, pending in
            let file = try decoder.decode(PDFFile.self, from: data)
            guard !pending, key(file) == slot else { throw LibraryError.invalid }
            rows.append(file)
            return true
        }
        try PDFBackup.validate(rows)
        rows.sort { ($0.added, $0.id) > ($1.added, $1.id) }
        cached = rows
        return rows
    }

    private func save(_ file: PDFFile) throws {
        try db.put(key(file), encoder.encode(file))
        if let index = cached?.firstIndex(where: { $0.id == file.id }) {
            cached?[index] = file
        } else {
            cached?.insert(file, at: 0)
        }
    }

    func install(_ copy: PDFFile, from staging: URL?) throws -> PDFFile {
        try PDFBackup.validate([copy])
        let rows = try list()
        let prior = rows.first { $0.id == copy.id }
        let file = try prior?.refreshed(by: copy) ?? copy
        guard !rows.contains(where: { $0.digest == file.digest && ($0.pages != file.pages || $0.bytes != file.bytes) })
        else { throw LibraryError.invalid }
        if let staging {
            guard staging.deletingLastPathComponent().standardizedFileURL.path == directory.standardizedFileURL.path,
                  staging.pathExtension == "part",
                  UUID(uuidString: staging.deletingPathExtension().lastPathComponent) != nil else { throw LibraryError.invalid }
            // Queue metadata first, then publish the verified bytes atomically
            // in the same directory. A failed rename rolls the row back.
            try save(file)
            guard rename(staging.path, url(file).path) == 0 else {
                throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
            }
        } else {
            guard prior != nil else { throw LibraryError.invalid }
            try save(file)
        }
        return file
    }

    func associate(_ file: PDFFile, with paper: Paper, replacing previous: String?) throws -> PDFFile {
        let rows = try list()
        guard let current = rows.first(where: { $0.id == file.id }) else { throw LibraryError.invalid }
        var target = try current.associated(with: paper, replacing: previous)
        if let known = rows.first(where: { $0.id == target.id }), known.visited >= target.visited {
            target = known
        }
        try db.delete(key(current))
        cached?.removeAll { $0.id == current.id }
        try save(target)
        return target
    }

    func remove(_ file: PDFFile) throws {
        guard let current = try list().first(where: { $0.id == file.id }) else { return }
        try db.delete(key(current))
        cached?.removeAll { $0.id == current.id }
        let manager = FileManager.default
        if cached?.contains(where: { $0.digest == current.digest }) == false, manager.fileExists(atPath: url(current).path) {
            try manager.removeItem(at: url(current))
        }
    }

    func record(_ file: PDFFile, viewport: ReadingViewport, at: Int) throws -> PDFFile? {
        guard var next = try list().first(where: { $0.id == file.id }),
              next.source == file.source, next.start == file.start, (1...next.pages).contains(viewport.page),
              next.visited < at else { return nil }
        next.page = viewport.page
        next.x = viewport.point?.x
        next.y = viewport.point?.y
        next.widthRatio = viewport.widthRatio
        next.region = viewport.region
        next.visited = at
        try PDFBackup.validate([next])
        try save(next)
        return next
    }

    /// A new reading on this phone can survive a concurrent remote
    /// clear. In that case only the other, removed scopes lose progress.
    enum Removal {
        case all
        case confirmed(through: Int, retained: PDFPosition?)
        case scopes(Set<String>)

        init?(from prior: LibraryValue?, to current: LibraryValue?,
              base: LibraryValue? = nil, incoming: LibraryValue? = nil) {
            guard case .paper(let old) = prior, old.opened > 0 else { return nil }
            guard case .paper(let next) = current, next.opened > 0 else {
                self = .all
                return
            }
            // The server cleared all visits. A concurrent edit kept this
            // paper open, possibly in another rendition of the *same* scope.
            if case .paper(let saved) = base, saved.opened > 0,
               case .paper(let remote) = incoming, remote.opened == 0 {
                self = .confirmed(through: saved.opened, retained: next.pdfPosition)
                return
            }
            guard let before = old.pdfPosition, before != next.pdfPosition else { return nil }
            let gone = before.scopes.subtracting(next.pdfPosition?.scopes ?? [])
            guard !gone.isEmpty else { return nil }
            self = .scopes(gone)
        }

        func includes(_ file: PDFFile) -> Bool {
            switch self {
            case .all: return true
            case .confirmed(let through, let retained):
                let live = retained?.exact(file.source, first: file.origin.first, last: file.origin.last)
                return file.visited <= through && file.visited != live?.at
            case .scopes(let scopes):
                return scopes.contains(PDFPosition.key(file.source, first: file.origin.first, last: file.origin.last))
            }
        }
    }

    func clear(where erase: (PDFFile) -> Bool) throws {
        var rows = try list()
        for i in rows.indices where erase(rows[i]) {
            var file = rows[i]
            guard file.visited != 0 || file.page != 1 || file.x != nil || file.widthRatio != nil || file.region != nil
            else { continue }
            file.visited = 0
            file.page = 1
            file.x = nil
            file.y = nil
            file.widthRatio = nil
            file.region = nil
            try db.put(key(file), encoder.encode(file))
            rows[i] = file
        }
        cached = rows
    }
}
