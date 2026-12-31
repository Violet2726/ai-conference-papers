import Foundation
import CPlatform

/// An account has exactly one database. The anonymous library is never sent on login.
public actor LibraryStore {
    public nonisolated let owner: String?
    private let db: PrivateDatabase
    private var cached: LibrarySnapshot?
    private let encoder = JSONEncoder()
    private let decoder = JSONDecoder()

    private struct Row: Codable {
        let table, key: String
        var value: LibraryValue?
        var revision = 0
        var shadow: LibraryValue?
        var mutation: String?
        var slot: String { table + "/" + key }
        mutating func edit(_ value: LibraryValue?, sync: Bool) {
            self.value = value
            mutation = sync ? UUID().uuidString.lowercased() : nil
        }
    }

    public init(directory: URL, owner: String? = nil) throws {
        if let owner, UUID(uuidString: owner) == nil { throw LibraryError.wrongAccount }
        self.owner = owner
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let file = directory.appending(path: (owner ?? "device") + ".sqlite")
        db = try PrivateDatabase(file)
    }

    private func row(_ table: String, _ key: String) throws -> Row {
        guard let data = try db.get(table + "/" + key) else { return Row(table: table, key: key) }
        return try decoder.decode(Row.self, from: data)
    }

    private func write(_ row: Row) throws {
        cached = nil
        try row.value?.checked()
        try db.put(row.slot, encoder.encode(row), pending: row.mutation != nil)
    }

    public func verify() throws -> LibrarySnapshot {
        try db.verify()
        cached = nil
        let state = try snapshot()
        for entry in state.entries.values { try LibraryValue.paper(entry).checked() }
        for saved in state.queries { try LibraryValue.query(saved).checked() }
        for text in state.translations { try LibraryValue.translation(text).checked() }
        return state
    }

    public func snapshot() throws -> LibrarySnapshot {
        if let cached { return cached }
        var result = LibrarySnapshot()
        try db.scan("WHERE slot LIKE 'papers/%' OR slot LIKE 'queries/%' OR slot LIKE 'translations/%'") { data in
            let row = try decoder.decode(Row.self, from: data)
            if row.mutation != nil { result.pending += 1 }
            switch row.value {
            case .paper(let value): result.entries[value.id] = value
            case .query(let value): result.queries.append(value)
            case .translation(let value): result.translations.append(value)
            case nil: break
            }
            return true
        }
        try db.scan("WHERE slot LIKE 'dispute/%'") {
            result.conflicts.append(try decoder.decode(LibraryConflict.self, from: $0))
            return true
        }
        cached = result
        return result
    }

    @discardableResult
    public func change(card: Paper, snapshot: String, _ edit: @Sendable (inout LibraryEntry) throws -> Void) throws -> LibraryEntry {
        var current = try row("papers", card.id)
        var entry = LibraryEntry(card: card, snapshot: snapshot)
        if case .paper(let old) = current.value {
            entry = old
            if entry.snapshot != snapshot {
                entry.snapshot = snapshot
                entry.card = card.libraryCard
                entry.position = nil
                entry.searchId = nil
            }
        }
        try edit(&entry)
        guard entry.id == card.id else { throw LibraryError.invalid }
        if current.value != .paper(entry) {
            var next = cached
            let pending = current.mutation != nil
            current.edit(.paper(entry), sync: owner != nil)
            try write(current)
            next?.entries[card.id] = entry
            if !pending && current.mutation != nil { next?.pending += 1 }
            cached = next
        }
        return entry
    }

    @discardableResult
    public func savePosition(_ point: LibraryEntry.Position, for paper: String) throws -> Bool {
        guard case .paper(let entry) = try row("papers", paper).value, entry.opened > 0,
              entry.snapshot == point.snapshot, (entry.position?.at ?? 0) < point.at else { return false }
        if let old = entry.position, old.section == point.section, abs(old.ratio - point.ratio) < 0.001 { return false }
        try change(card: entry.card, snapshot: entry.snapshot) { $0.position = point }
        return true
    }

    public func remember(query: Query, id: String, snapshot pin: String, at: Int, pinned: Bool? = nil) throws {
        let state = try snapshot()
        let prior = state.queries.first { $0.id == id }
        let next = SavedSearch(id: id, snapshot: pin, query: try query.libraryQuery(),
                               at: at, pinned: pinned ?? prior?.pinned ?? false)
        try db.transaction {
            try save(.query(next))
            let recent = (state.queries.filter { $0.id != id } + [next])
                .filter { !$0.pinned }.sorted { ($0.at, $0.id) > ($1.at, $1.id) }
            for old in recent.dropFirst(20) { try remove(.query(old)) }
        }
    }

    public func clearHistory() throws {
        let state = try snapshot()
        try db.transaction {
            for q in state.queries where !q.pinned { try remove(.query(q)) }
            for entry in state.entries.values where entry.opened > 0 || entry.position != nil || entry.searchId != nil {
                if entry.tags?.isEmpty != false && entry.saved == 0 && entry.note.isEmpty && entry.version == 0 && !entry.read {
                    try remove(.paper(entry))
                } else {
                    var kept = entry
                    kept.opened = 0
                    kept.position = nil
                    kept.pdfPosition = nil
                    kept.searchId = nil
                    try save(.paper(kept))
                }
            }
        }
    }

    public func saveTranslation(_ value: Translation) throws {
        let prior = try row("translations", value.key)
        if case .translation(let previous) = prior.value,
           previous.created > value.created || (previous.title == value.title && previous.abstract == value.abstract &&
            previous.retainedOnly == value.retainedOnly && previous.signals == value.signals) { return }
        try save(.translation(value))
    }

    public func save(_ value: LibraryValue) throws {
        var current = try row(value.table, value.key)
        if current.value == value { return }
        current.edit(value, sync: owner != nil)
        try write(current)
    }

    public func remove(_ value: LibraryValue) throws {
        var current = try row(value.table, value.key)
        guard current.value == value else { throw LibraryError.conflict }
        current.edit(nil, sync: owner != nil)
        try write(current)
    }

    public func importMissing(_ values: [LibraryValue]) throws -> Int {
        try db.transaction {
            var count = 0
            for value in values {
                let current = try row(value.table, value.key)
                if current.value == nil && current.revision == 0 && current.mutation == nil {
                    try save(value)
                    count += 1
                }
            }
            return count
        }
    }

    private func cursor() throws -> Int {
        guard let data = try db.get("cursor") else { return 0 }
        return try decoder.decode(Int.self, from: data)
    }

    public func batch() throws -> SyncBatch {
        guard owner != nil else { throw LibraryError.wrongAccount }
        var edits = [SyncBatch.Edit]()
        var total = 0
        try db.scan("WHERE pending=1 ORDER BY rowid LIMIT 100") { data in
            let current = try decoder.decode(Row.self, from: data)
            guard let mutation = current.mutation else { throw LibraryError.invalid }
            let edit = SyncBatch.Edit(table: current.table, key: current.key, mutation: mutation,
                                      base: current.revision, value: current.value)
            let size = try encoder.encode(edit).count
            if total + size > 1_400_000 {
                if edits.isEmpty { throw LibraryError.oversized }
                return false
            }
            total += size + 1
            edits.append(edit)
            return true
        }
        return SyncBatch(cursor: try cursor(), edits: edits)
    }

    /// Apply one page, including receipts and cursor, in a single durable transaction.
    /// If the user edited while a request was in flight, acknowledge only what was sent.
    public func apply(_ result: SyncResult, sent: SyncBatch, owner expected: String) throws {
        guard owner == expected else { throw LibraryError.wrongAccount }
        guard result.cursor >= sent.cursor, result.cursor == (result.changes.last?.revision ?? sent.cursor),
              !result.more || result.cursor > sent.cursor else { throw LibraryError.invalid }
        var incoming = [String: SyncResult.Remote]()
        for ack in result.accepted {
            guard let edit = sent.edits.first(where: { $0.mutation == ack.mutation }), ack.revision > 0 else {
                throw LibraryError.invalid
            }
            let record = SyncResult.Remote(table: edit.table, key: edit.key, mutation: edit.mutation,
                                           value: edit.value, revision: ack.revision)
            incoming[record.id] = record
        }
        for remote in result.conflicts + result.changes {
            guard ["papers", "translations", "queries"].contains(remote.table),
                  !remote.key.contains("/"), !remote.key.isEmpty, remote.revision > 0,
                  remote.value == nil || (remote.value?.table == remote.table && remote.value?.key == remote.key) else {
                throw LibraryError.invalid
            }
            try remote.value?.checked()
            if remote.revision > (incoming[remote.id]?.revision ?? 0) { incoming[remote.id] = remote }
        }
        try db.transaction {
            guard try cursor() == sent.cursor else { throw LibraryError.invalid }
            for remote in incoming.values {
                var current = try row(remote.table, remote.key)
                if current.revision >= remote.revision { continue }
                if let mutation = current.mutation, mutation != remote.mutation {
                    if !sent.edits.contains(where: { $0.mutation == remote.mutation && $0.key == remote.key && $0.table == remote.table }) {
                        let merged = LibraryValue.reconcile(current.shadow, current.value, remote.value)
                        if merged.conflict {
                            let item = LibraryConflict(id: mutation, table: current.table, key: current.key,
                                                       local: current.value, remote: remote.value)
                            try db.put("dispute/" + mutation, encoder.encode(item))
                        }
                        current.edit(merged.value, sync: merged.value != remote.value)
                    }
                } else { current.edit(remote.value, sync: false) }
                current.revision = remote.revision
                current.shadow = remote.value
                try write(current)
            }
            try db.put("cursor", encoder.encode(result.cursor))
        }
    }

    public func resolve(_ dispute: LibraryConflict, keepLocal: Bool) throws {
        try db.transaction {
            let slot = "dispute/" + dispute.id
            guard try db.get(slot) != nil else { throw LibraryError.conflict }
            if keepLocal {
                var current = try row(dispute.table, dispute.key)
                if case .paper(let local) = dispute.local, case .paper(var currentEntry) = current.value {
                    if case .paper(let previous) = dispute.remote, previous.note != currentEntry.note { throw LibraryError.conflict }
                    currentEntry.note = local.note
                    currentEntry.version = max(currentEntry.version, local.version) + 1
                    currentEntry.modified = Int(Date().timeIntervalSince1970 * 1000)
                    current.edit(.paper(currentEntry), sync: true)
                } else {
                    guard current.value == dispute.remote else { throw LibraryError.conflict }
                    current.edit(dispute.local, sync: true)
                }
                try write(current)
            }
            cached = nil
            try db.delete(slot)
        }
    }

    public func saveReceipt(_ key: String, bytes: Data) throws {
        guard owner != nil, UUID(uuidString: key) != nil else { throw LibraryError.invalid }
        try db.put("operation/" + key, bytes)
    }

    /// Move from request identity to accepted job identity without a crash window.
    /// The outbox contains no source text, model credentials or file grants.
    public func acknowledge(_ key: String, followSummary job: String? = nil) throws {
        guard UUID(uuidString: key) != nil else { throw LibraryError.invalid }
        try db.transaction {
            guard try db.get("operation/" + key) != nil else { return }
            if let job {
                guard UUID(uuidString: job) != nil else { throw LibraryError.invalid }
                try db.put("summary/" + job, encoder.encode(job))
            }
            try db.delete("operation/" + key)
        }
    }

    public func summariesToCollect() throws -> Set<String> {
        var ids = Set<String>()
        try db.scan("WHERE slot LIKE 'summary/%'") { data in
            let id = try decoder.decode(String.self, from: data)
            guard UUID(uuidString: id) != nil else { throw LibraryError.invalid }
            ids.insert(id)
            return true
        }
        return ids
    }

    /// Only a locally submitted job still awaiting its first result can auto-save.
    /// A delayed response must never recreate a translation removed by the reader.
    @discardableResult
    public func finishSummary(_ job: String, saving record: Translation? = nil) throws -> Bool {
        guard UUID(uuidString: job) != nil else { throw LibraryError.invalid }
        return try db.transaction {
            guard try db.get("summary/" + job) != nil else { return false }
            if let record { try saveTranslation(record) }
            try db.delete("summary/" + job)
            return true
        }
    }

    public func receipts() throws -> [Data] {
        var items = [Data]()
        try db.scan("WHERE slot LIKE 'operation/%'") { items.append($0); return true }
        return items
    }
}
