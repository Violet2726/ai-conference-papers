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
        func paperID(_ id: String) -> Bool {
            id.utf8.count <= 160 && id.matches(#"^[a-z][a-z0-9]{1,15}-[0-9]{4}-[A-Za-z0-9_-][A-Za-z0-9_.-]*\z"#)
        }
        func time(_ n: Int) -> Bool { (0...9_007_199_254_740_991).contains(n) }
        func hash(_ id: String) -> Bool {
            id.utf8.count == 64 && id.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
        }
        switch self {
        case .paper(let entry):
            guard entry.note.utf16.count <= 64000, (entry.tags ?? []).allSatisfy({
                !$0.isEmpty && $0 == $0.trimmed && $0.utf16.count <= 64
            }) else { throw LibraryError.oversized }
            guard paperID(entry.id), !entry.card.title.trimmed.isEmpty, time(entry.card.year),
                  hash(entry.snapshot), time(entry.version), time(entry.saved), time(entry.modified), time(entry.opened),
                  entry.searchId.map({ hash($0) && entry.opened > 0 }) ?? true else { throw LibraryError.invalid }
            if let p = entry.position {
                guard [".reader-page", ".abstract-block", ".notes-area"].contains(p.section),
                      (0...1).contains(p.ratio), time(p.at), hash(p.snapshot) else { throw LibraryError.invalid }
            }
            if let p = entry.pdfPosition {
                guard entry.opened > 0 else { throw LibraryError.invalid }
                var seen = Set<String>()
                for (i, part) in ([p] + (p.others ?? [])).enumerated() {
                    guard i == 0 || part.others == nil, hash(part.sha256), part.page > 0, time(part.page),
                          time(part.at), seen.insert(part.key).inserted else { throw LibraryError.invalid }
                    if part.first != nil || part.last != nil {
                        guard let start = part.first, let end = part.last, start > 0, time(end),
                              start <= part.page, part.page <= end else { throw LibraryError.invalid }
                    }
                    if let copy = part.copy {
                        guard UUID(uuidString: copy.id) != nil, ["monolingual", "bilingual"].contains(copy.kind),
                              (0...1).contains(copy.point?.x ?? 0), (0...1).contains(copy.point?.y ?? 0) else {
                            throw LibraryError.invalid
                        }
                    }
                }
            }
        case .query(let saved):
            guard hash(saved.snapshot), hash(saved.id), time(saved.at) else { throw LibraryError.invalid }
            _ = try saved.query.libraryQuery()
        case .translation(let t):
            guard t.target == "zh-CN", hash(t.key), hash(t.sourceHash), time(t.created), paperID(t.paperId),
                  !t.title.isEmpty, t.title.utf16.count <= 64000, t.abstract.utf16.count <= 150000,
                  !t.model.isEmpty, t.model.utf16.count <= 8200, t.signals.allSatisfy({ signal in
                    signal.code.utf16.count <= 4096 && signal.fields.allSatisfy { $0.utf16.count <= 4096 }
                  }) else { throw LibraryError.invalid }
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
