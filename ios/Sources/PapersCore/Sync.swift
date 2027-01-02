import Foundation

public enum LibraryError: LocalizedError, Equatable {
    case storage, invalid, conflict, oversized, recordSize, wrongAccount
    public var errorDescription: String? {
        switch self {
        case .storage: "无法读写本机书库，请检查可用空间及设备解锁状态。"
        case .invalid: "书库记录格式或同步版本不一致。已保留本机数据。"
        case .conflict: "笔记已有新版本，请对照修改后再保存。"
        case .oversized: "笔记最多 64,000 字符，每个标签最多 64 字符。"
        case .recordSize: "单条记录超出云端同步的 1 MB 限制。"
        case .wrongAccount: "账号已切换，请重新打开。"
        }
    }
}

func isPaperID(_ id: String) -> Bool {
    guard id.utf8.count <= 160, let prefix = id.split(separator: "-", maxSplits: 1).first,
          prefix == prefix.lowercased() else { return false }
    return (try? CatalogEngine().call(.init(op: "paper_id", text: id))) == true
}

private func hash(_ id: String) -> Bool {
    id.utf8.count == 64 && id.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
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
        func time(_ n: Int) -> Bool { (0...9_007_199_254_740_991).contains(n) }
        switch self {
        case .paper(let entry):
            guard entry.note.utf16.count <= 64000, (entry.tags ?? []).allSatisfy({
                !$0.text.isEmpty && $0.text == $0.text.trimmed && $0.text.utf16.count <= 64
            }) else { throw LibraryError.oversized }
            guard isPaperID(entry.id), !entry.card.title.trimmed.isEmpty, time(entry.card.year),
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
            guard hash(saved.snapshot), hash(saved.id), time(saved.at),
                  try fingerprint(saved.query.identityBytes(snapshot: saved.snapshot)) == saved.id else {
                throw LibraryError.invalid
            }
        case .translation(let t):
            guard t.target == "zh-CN", hash(t.key), hash(t.sourceHash), time(t.created), isPaperID(t.paperId),
                  !t.title.isEmpty, t.title.utf16.count <= 64000, t.abstract.utf16.count <= 150000,
                  !t.model.isEmpty, t.model.utf16.count <= 8200, t.signals.allSatisfy({ signal in
                    signal.code.utf16.count <= 4096 && signal.fields.allSatisfy { $0.utf16.count <= 4096 }
                  }) else { throw LibraryError.invalid }
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.withoutEscapingSlashes]
            let identity = [t.paperId, t.sourceHash, t.target, t.model]
            guard try fingerprint(encoder.encode(identity)) == t.key else { throw LibraryError.invalid }
        }
    }

    func checkSize() throws {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes]
        guard try encoder.encode(self).count <= 1024 * 1024 else { throw LibraryError.recordSize }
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
    }
    public struct Receipt: Codable, Sendable {
        public let mutation: String
        public let revision: Int
    }
    public let cursor: Int
    public let more: Bool
    public let changes, conflicts: [Remote]
    public let accepted: [Receipt]

    func validated(for sent: SyncBatch) throws -> [Remote] {
        struct Exchange: Encodable {
            let sent: SyncBatch
            let reply: SyncResult
        }
        let rows: [Remote] = try checkSync("sync_page", Exchange(sent: sent, reply: self))
        for row in rows {
            if let value = row.value {
                guard value.table == row.table, value.key == row.key else { throw LibraryError.invalid }
                try value.checked()
            }
        }
        return rows
    }
}

// A tombstone must be an explicit null. Synthesized optional decoding
// would also delete a local record if a response omitted the value field.
extension SyncResult.Remote {
    private enum CodingKeys: String, CodingKey { case table, key, mutation, value, revision }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        try self.init(table: c.decode(String.self, forKey: .table), key: c.decode(String.self, forKey: .key),
                      mutation: c.decode(String.self, forKey: .mutation),
                      value: c.decode(LibraryValue?.self, forKey: .value),
                      revision: c.decode(Int.self, forKey: .revision))
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(table, forKey: .table)
        try c.encode(key, forKey: .key)
        try c.encode(mutation, forKey: .mutation)
        try c.encode(value, forKey: .value)
        try c.encode(revision, forKey: .revision)
    }
}

private func checkSync<T: Decodable>(_ operation: String, _ input: some Encodable) throws -> T {
    do {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes]
        return try CatalogEngine().call(.init(op: operation), body: encoder.encode(input))
    } catch {
        throw LibraryError.invalid
    }
}

struct Reconciliation: Decodable {
    let value: LibraryValue?
    let conflict, changed: Bool

    private struct Edit: Encodable {
        let table: String
        let base, local, remote: LibraryValue?
        let unconfirmed: Bool
        let attempted: [String]
    }

    static func fields(_ edit: SyncBatch.Edit, base: LibraryValue?, prior: [String]) throws -> [String] {
        try checkSync("sync_fields", Edit(table: edit.table, base: base, local: edit.value,
                                         remote: nil, unconfirmed: false, attempted: prior))
    }

    static func resolve(table: String, base: LibraryValue?, local: LibraryValue?,
                        remote: LibraryValue?, unconfirmed: Bool = false, attempted: [String] = []) throws -> Self {
        try checkSync("reconcile", Edit(table: table, base: base, local: local, remote: remote,
                                       unconfirmed: unconfirmed, attempted: attempted))
    }
}

public struct LibraryConflict: Codable, Identifiable, Equatable, Sendable {
    public let id, table, key: String
    public let local, remote: LibraryValue?

    func applying(_ choice: LibraryStore.Resolution, to current: LibraryValue?, at: Int) throws -> Reconciliation {
        struct Review: Encodable {
            let dispute: LibraryConflict
            let current: LibraryValue?
            let choice: LibraryStore.Resolution
            let at: Int

            private enum Keys: CodingKey { case table, local, remote, current, choice, at }
            func encode(to encoder: Encoder) throws {
                var c = encoder.container(keyedBy: Keys.self)
                try c.encode(dispute.table, forKey: .table)
                try c.encode(dispute.local, forKey: .local)
                try c.encode(dispute.remote, forKey: .remote)
                try c.encode(current, forKey: .current)
                try c.encode(choice.rawValue, forKey: .choice)
                try c.encode(at, forKey: .at)
            }
        }
        return try checkSync("resolve_conflict", Review(dispute: self, current: current, choice: choice, at: at))
    }
}

public struct LibrarySnapshot: Sendable {
    /// Changes only when an entry changes, even when a sync updates receipts.
    public internal(set) var entryRevision = UUID()
    public var entries = [String: LibraryEntry]()
    public var queries = [SavedSearch]()
    public var translations = [Translation]()
    public var conflicts = [LibraryConflict]()
    public var pending = 0
    public init() {}
}
