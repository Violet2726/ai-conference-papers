import Foundation

public enum LibraryError: LocalizedError, Equatable {
    case storage, invalid, conflict, oversized, wrongAccount
    public var errorDescription: String? {
        switch self {
        case .storage: "无法读写本机书库，请检查可用空间及设备解锁状态。"
        case .invalid: "书库记录格式或同步版本不一致。已保留本机数据。"
        case .conflict: "笔记已有新版本，请对照修改后再保存。"
        case .oversized: "笔记最多 64,000 字符，每个标签最多 64 字符。"
        case .wrongAccount: "账号已切换，请重新打开。"
        }
    }
}

public enum LibraryValue: Sendable, Equatable, Codable {
    case paper(LibraryEntry), query(SavedSearch), translation(Translation)

    public var key: String {
        switch self {
        case .paper(let value): value.id
        case .query(let value): value.id
        case .translation(let value): value.key
        }
    }
    public var table: String {
        switch self {
        case .paper: "papers"
        case .query: "queries"
        case .translation: "translations"
        }
    }
    public func encode(to encoder: Encoder) throws {
        switch self {
        case .paper(let value): try value.encode(to: encoder)
        case .query(let value): try value.encode(to: encoder)
        case .translation(let value): try value.encode(to: encoder)
        }
    }
    private enum Keys: CodingKey { case card, query, paperId }
    public init(from decoder: Decoder) throws {
        let keys = try decoder.container(keyedBy: Keys.self)
        if keys.contains(.card) { self = .paper(try LibraryEntry(from: decoder)) }
        else if keys.contains(.query) { self = .query(try SavedSearch(from: decoder)) }
        else if keys.contains(.paperId) { self = .translation(try Translation(from: decoder)) }
        else { throw LibraryError.invalid }
    }

    func checked() throws {
        guard !key.isEmpty, !key.contains("/"), key.utf8.count < 512 else { throw LibraryError.invalid }
        switch self {
        case .paper(let entry):
            guard entry.note.utf16.count <= 64000, (entry.tags ?? []).allSatisfy({
                !$0.isEmpty && $0 == $0.trimmed && $0.utf16.count <= 64
            }) else { throw LibraryError.oversized }
            guard entry.snapshot.matches("^[0-9a-f]{64}$"), entry.version >= 0, entry.saved >= 0,
                  entry.modified >= 0, entry.opened >= 0, (entry.pdfPosition == nil || entry.opened > 0)
            else { throw LibraryError.invalid }
        case .query(let saved):
            guard saved.snapshot.matches("^[0-9a-f]{64}$"), saved.id.matches("^[0-9a-f]{64}$") else {
                throw LibraryError.invalid
            }
        case .translation(let t):
            guard t.target == "zh-CN", t.key.matches("^[0-9a-f]{64}$"),
                  t.sourceHash.matches("^[0-9a-f]{64}$") else { throw LibraryError.invalid }
        }
    }

    static func reconcile(_ base: Self?, _ local: Self?, _ remote: Self?) -> (value: Self?, conflict: Bool) {
        switch (local, remote) {
        case (.paper(let entry), .paper(let other)):
            var initial: LibraryEntry?
            if case .paper(let b) = base { initial = b }
            let result = entry.merge(base: initial, remote: other)
            return (.paper(result.value), result.conflict)
        case (.query(let entry), .query(var other)):
            var pinned = false
            if case .query(let b) = base { pinned = b.pinned }
            if entry.pinned != pinned { other.pinned = entry.pinned }
            other.at = max(entry.at, other.at)
            return (.query(other), false)
        case (.translation(let entry), .translation(let other)):
            return (remote, entry.title != other.title || entry.abstract != other.abstract)
        case (nil, nil): return (nil, false)
        default: return (remote, base != (remote ?? local))
        }
    }
}

public struct SyncBatch: Codable, Sendable {
    public struct Edit: Codable, Sendable {
        public let table, key, mutation: String
        public let base: Int
        public let value: LibraryValue?
        public func encode(to encoder: Encoder) throws {
            var c = encoder.container(keyedBy: CodingKeys.self)
            try c.encode(table, forKey: .table)
            try c.encode(key, forKey: .key)
            try c.encode(mutation, forKey: .mutation)
            try c.encode(base, forKey: .base)
            try c.encode(value, forKey: .value)
        }
    }
    public let cursor: Int
    public let edits: [Edit]
}

public struct SyncResult: Codable, Sendable {
    public struct Remote: Codable, Sendable {
        public let table, key, mutation: String
        public var value: LibraryValue?
        public let revision: Int
        var id: String { table + "/" + key }
    }
    public struct Receipt: Codable, Sendable {
        public let mutation: String
        public let revision: Int
    }
    public let cursor: Int
    public let more: Bool
    public let changes, conflicts: [Remote]
    public let accepted: [Receipt]
}

public struct LibraryConflict: Codable, Identifiable, Sendable {
    public let id, table, key: String
    public let local, remote: LibraryValue?
}

public struct LibrarySnapshot: Sendable {
    public var entries = [String: LibraryEntry]()
    public var queries = [SavedSearch]()
    public var translations = [Translation]()
    public var conflicts = [LibraryConflict]()
    public var pending = 0
    public init() {}
}
