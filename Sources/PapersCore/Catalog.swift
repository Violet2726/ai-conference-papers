import Foundation
import CPlatform

public struct CatalogInfo: Decodable, Sendable {
    public struct Edition: Decodable, Identifiable, Sendable {
        public struct Coverage: Decodable, Sendable { public let abstract, pdf_url: Int }
        public let key, venue: String
        public let year, records: Int
        public let coverage: Coverage
        public var id: String { key }
    }

    public let snapshot, release: String
    public let records: Int
    public let editions: [Edition]
    public let synthetic: Bool
}

/// SDK cards and details have the same public identity. Only the latter carry evidence.
public struct Paper: Identifiable, Codable, Hashable, Sendable {
    public struct Evidence: Codable, Hashable, Sendable {
        public struct Credit: Codable, Hashable, Sendable {
            public let provider, locator, observed_on, transform: String
        }
        public let source, locator, observed_on, metadata: String
        public let publication, preprint, notice, effective_on, doi_unresolved_on: String?
        public let abstract: Credit?
        public let missing: [String: String]
    }
    public struct Relation: Codable, Hashable, Sendable {
        public let id, kind: String
    }
    public let id, venue, title, status: String
    public let year: Int
    public let authors: [String]
    public let track, topic, presentation: String?
    public let abstract, url, pdf_url, doi, openreview_id: String?
    public let evidence: Evidence?
    public let relations: [Relation]?

    var libraryCard: Self {
        Self(id: id, venue: venue, title: title, status: status, year: year, authors: authors,
             track: track, topic: topic, presentation: presentation, abstract: nil, url: nil, pdf_url: nil,
             doi: nil, openreview_id: nil, evidence: nil, relations: nil)
    }

    public var inactive: Bool { status == "withdrawn" || status == "retracted" }
    public var citation: String {
        "\(authors.joined(separator: ", ")). \(title). \(venue) \(year)." +
            (doi.map { " https://doi.org/" + $0 } ?? url.map { " " + $0 } ?? "")
    }
}

public enum CatalogError: LocalizedError, Equatable {
    case integrity, missing, ambiguous([String]), invalid(String)
    public var errorDescription: String? {
        switch self {
        case .integrity: "无法验证本机论文目录，请重新安装完整版本。"
        case .missing: "这个标识不在当前目录中。"
        case .ambiguous(let ids): "匹配多篇论文，请使用论文 ID：" + ids.joined(separator: "、")
        case .invalid(let reason): reason
        }
    }
}

/// Single read-only connection owned by Catalog. Bundled data never enters a writable database.
final class Archive {
    private let db: OpaquePointer
    let decoder = JSONDecoder()

    init(url: URL) throws {
        var handle: OpaquePointer?
        guard sqlite3_open_v2(url.path, &handle, SQLITE_OPEN_READONLY | SQLITE_OPEN_NOMUTEX, nil) == SQLITE_OK,
              let handle else {
            sqlite3_close(handle)
            throw CatalogError.integrity
        }
        db = handle
        sqlite3_exec(db, "PRAGMA cache_size=-4096", nil, nil, nil)
    }
    deinit { sqlite3_close(db) }

    func verify() throws {
        guard validPages(in: db) else { throw CatalogError.integrity }
    }

    private func read<T>(_ sql: String, _ key: String, _ block: (OpaquePointer) throws -> T) throws -> T {
        var statement: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &statement, nil) == SQLITE_OK, let statement else {
            throw CatalogError.integrity
        }
        return try key.withCString { bytes in
            defer { sqlite3_finalize(statement) }
            guard sqlite3_bind_text(statement, 1, bytes, -1, nil) == SQLITE_OK else {
                throw CatalogError.integrity
            }
            return try block(statement)
        }
    }

    private func bytes(_ sql: String, _ key: String) throws -> Data? {
        try read(sql, key) { stmt in
            let status = sqlite3_step(stmt)
            if status == SQLITE_DONE { return nil }
            guard status == SQLITE_ROW, let ptr = sqlite3_column_blob(stmt, 0) else { throw CatalogError.integrity }
            return Data(bytes: ptr, count: Int(sqlite3_column_bytes(stmt, 0)))
        }
    }

    private func inflate(_ data: Data) throws -> Data {
        guard data.count > 4 else { throw CatalogError.integrity }
        let size = Int(UInt32(littleEndian: data.withUnsafeBytes { $0.loadUnaligned(as: UInt32.self) }))
        guard size > 0, size <= 64 << 20 else { throw CatalogError.integrity }
        var buffer = Data(count: size)
        var actual = uLongf(size)
        let status = buffer.withUnsafeMutableBytes { dst in
            data.withUnsafeBytes { src in
                uncompress(dst.bindMemory(to: UInt8.self).baseAddress!, &actual,
                           src.bindMemory(to: UInt8.self).baseAddress! + 4, uLong(data.count - 4))
            }
        }
        guard status == Z_OK, actual == size else { throw CatalogError.integrity }
        return buffer
    }

    func block(_ key: String) throws -> Data {
        guard let data = try bytes("SELECT data FROM blocks WHERE key=?", key) else { throw CatalogError.integrity }
        return try inflate(data)
    }

    func decode<T: Decodable>(_ key: String) throws -> T {
        try decoder.decode(T.self, from: block(key))
    }

    func integers<T: FixedWidthInteger>(_ key: String, count: Int) throws -> [T] {
        let raw = try block(key)
        guard raw.count == count * MemoryLayout<T>.stride else { throw CatalogError.integrity }
        var values = [T](repeating: 0, count: count)
        _ = values.withUnsafeMutableBytes { raw.copyBytes(to: $0) }
        #if _endian(big)
        return values.map { T(littleEndian: $0) }
        #else
        return values
        #endif
    }

    func route(_ key: String) throws -> [Int] {
        guard let data = try bytes("SELECT data FROM routes WHERE key=?", key) else { return [] }
        return try decoder.decode([Int].self, from: data)
    }

    func positions(_ term: String, count: Int) throws -> [Int] {
        guard let data = try bytes("SELECT data FROM terms WHERE key=?", term) else { return [] }
        var result = [Int]()
        var delta = 0, bits = 0, position = 0
        for byte in try inflate(data) {
            delta |= Int(byte & 127) << bits
            if byte < 128 {
                position += delta
                guard position < count << 16, delta > 0 || result.isEmpty else { throw CatalogError.integrity }
                result.append(position)
                bits = 0
                delta = 0
            } else {
                bits += 7
                guard bits <= 35 else { throw CatalogError.integrity }
            }
        }
        guard bits == 0 else { throw CatalogError.integrity }
        return result
    }

    func completions(_ prefix: String) throws -> [String] {
        try read("SELECT key FROM terms WHERE key >= ? ORDER BY key LIMIT 33", prefix) { stmt in
            var words = [String]()
            while true {
                let status = sqlite3_step(stmt)
                if status == SQLITE_DONE { break }
                guard status == SQLITE_ROW, let ptr = sqlite3_column_text(stmt, 0) else { throw CatalogError.integrity }
                let word = String(cString: ptr)
                if !word.utf8.starts(with: prefix.utf8) { break }
                words.append(word)
            }
            guard words.count <= 32 else { throw CatalogError.invalid("前缀匹配超过 32 个词，请再输入几个字母。") }
            return words
        }
    }
}

public actor Catalog {
    public nonisolated let info: CatalogInfo
    let archive: Archive
    private var pages = [Int: Data]()
    private var recent = [Int]()
    var loaded: PositionalIndex?
    var last: Ranked?
    func clearPages() { pages.removeAll(); recent.removeAll() }

    public init(url: URL, allowFixture: Bool = false) throws {
        let archive = try Archive(url: url)
        let info: CatalogInfo = try archive.decode("info")
        guard (allowFixture || !info.synthetic), (1...2_000_000).contains(info.records),
              info.editions.reduce(0, { $0 + $1.records }) == info.records else { throw CatalogError.integrity }
        self.archive = archive
        self.info = info
    }

    func record(_ ordinal: Int, detail: Bool = false) throws -> Paper {
        guard (0..<info.records).contains(ordinal) else { throw CatalogError.integrity }
        let page = ordinal / 32, slot = ordinal % 32
        let data: Data
        if let available = pages[page] {
            data = available
        } else {
            data = try archive.block("papers/" + String(page))
            if recent.count >= 24 { pages.removeValue(forKey: recent.removeFirst()) }
            pages[page] = data
            recent.append(page)
        }
        let count = min(32, info.records - 32 * page)
        let header = 4 * (count + 1)
        guard data.count > header else { throw CatalogError.integrity }
        let range: Range<Int> = try data.withUnsafeBytes { raw in
            func offset(_ i: Int) -> Int {
                header + Int(UInt32(littleEndian: raw.loadUnaligned(fromByteOffset: i * 4, as: UInt32.self)))
            }
            let start = offset(slot), end = offset(slot + 1)
            guard start < end, end <= data.count, offset(0) == header, offset(count) == data.count else {
                throw CatalogError.integrity
            }
            return start..<end
        }
        let record = try archive.decoder.decode(Paper.self, from: data[range])
        return detail ? record : record.libraryCard
    }

    /// Optional post-install check. Check all SQLite pages and round-trip
    /// a set of evenly spaced records through the SDK identity lookup.
    public func verify() throws {
        try archive.verify()
        clearPages()
        for i in 0...info.editions.count {
            try Task.checkCancellation()
            let n = (info.records - 1) * i / info.editions.count
            let card = try record(n, detail: true)
            guard let source = card.evidence?.source, info.editions.contains(where: { $0.key == source }),
                  try paper(id: card.id) == card else { throw CatalogError.integrity }
        }
    }

    public func paper(id: String) throws -> Paper {
        guard let ordinal = try archive.route("id:" + id).first else { throw CatalogError.missing }
        let paper = try record(ordinal, detail: true)
        guard paper.id == id else { throw CatalogError.integrity }
        return paper
    }
}
