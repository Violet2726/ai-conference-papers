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
                !$0.isEmpty && $0 == $0.trimmed && $0.utf16.count <= 64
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

    /// The Web service may stop before the end of a batch when the next
    /// conflict would overflow the response. Keep that suffix in the outbox.
    func validated(for sent: SyncBatch) throws -> [Remote] {
        guard changes.count <= 100, cursor == (changes.last?.revision ?? sent.cursor),
              !more || cursor > sent.cursor else { throw LibraryError.invalid }
        var incoming = [String: Remote]()
        var answered = Set<String>()
        let revisions = 1...9_007_199_254_740_991
        for ack in accepted {
            guard let edit = sent.edits.first(where: { $0.mutation == ack.mutation }),
                  answered.insert(ack.mutation).inserted, revisions.contains(ack.revision),
                  ack.revision > edit.base else { throw LibraryError.invalid }
            let row = Remote(table: edit.table, key: edit.key, mutation: edit.mutation,
                             value: edit.value, revision: ack.revision)
            incoming[row.id] = row
        }
        for remote in conflicts {
            guard let edit = sent.edits.first(where: { $0.table == remote.table && $0.key == remote.key }),
                  remote.mutation != edit.mutation, remote.revision > edit.base,
                  answered.insert(edit.mutation).inserted else { throw LibraryError.invalid }
        }
        guard sent.edits.prefix(answered.count).allSatisfy({ answered.contains($0.mutation) }),
              answered.count == sent.edits.count || !conflicts.isEmpty else { throw LibraryError.invalid }
        var last = sent.cursor
        for change in changes {
            guard change.revision > last else { throw LibraryError.invalid }
            last = change.revision
        }
        for remote in conflicts + changes {
            guard revisions.contains(remote.revision), UUID(uuidString: remote.mutation) != nil,
                  ["papers", "translations", "queries"].contains(remote.table),
                  remote.table == "papers" ? isPaperID(remote.key) : hash(remote.key),
                  remote.value == nil || (remote.value?.table == remote.table && remote.value?.key == remote.key) else {
                throw LibraryError.invalid
            }
            try remote.value?.checked()
            if let prior = incoming[remote.id] {
                guard remote.revision != prior.revision || remote.mutation == prior.mutation else { throw LibraryError.invalid }
                if remote.revision < prior.revision { continue }
            }
            incoming[remote.id] = remote
        }
        return Array(incoming.values)
    }
}

public struct LibraryConflict: Codable, Identifiable, Sendable {
    public let id, table, key: String
    public let local, remote: LibraryValue?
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
