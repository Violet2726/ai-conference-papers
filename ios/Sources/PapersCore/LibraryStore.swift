import Foundation
import CPlatform

/// An account has exactly one database. The anonymous library is never sent on login.
public actor LibraryStore {
    public nonisolated let owner: String?
    private let db: PrivateDatabase
    private let pdfs: PDFIndex
    public nonisolated let pdfDirectory: URL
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
        pdfDirectory = directory.appending(path: "PDF").appending(path: owner ?? "device", directoryHint: .isDirectory)
        pdfs = PDFIndex(directory: pdfDirectory, db: db)
    }

    /// SQLite's page checks cannot detect a well-formed record filed under
    /// the wrong key, or an unsent edit missing from the outbox index.
    private func decodeRow(_ data: Data, slot: String, pending: Bool) throws -> Row {
        let item = try decoder.decode(Row.self, from: data)
        guard ["papers", "queries", "translations"].contains(item.table), item.slot == slot,
              item.revision >= 0, pending == (item.mutation != nil),
              item.mutation.map({ owner != nil && UUID(uuidString: $0) != nil }) ?? true,
              [item.value, item.shadow].allSatisfy({ $0 == nil || ($0?.key == item.key && $0?.table == item.table) })
        else { throw LibraryError.invalid }
        return item
    }

    private func decodeDispute(_ data: Data, slot: String) throws -> LibraryConflict {
        let item = try decoder.decode(LibraryConflict.self, from: data)
        let values = [item.local, item.remote].compactMap { $0 }
        guard slot == "dispute/" + item.id, UUID(uuidString: item.id) != nil, !values.isEmpty,
              values.allSatisfy({ $0.table == item.table && $0.key == item.key }) else {
            throw LibraryError.invalid
        }
        return item
    }

    private func row(_ table: String, _ key: String) throws -> Row {
        var item = Row(table: table, key: key)
        try db.scan("WHERE slot=?", key: item.slot) { slot, data, pending in
            item = try decodeRow(data, slot: slot, pending: pending)
            return false
        }
        // On a clean row the current value already is the last server value.
        if item.mutation == nil && item.revision > 0 { item.shadow = item.value }
        return item
    }

    private func write(_ row: Row, over prior: Row) throws {
        try row.value?.checked()
        let pending = row.mutation != nil
        var record = row
        if !pending { record.shadow = nil }
        if owner == nil && record.value == nil {
            try db.delete(record.slot)
        } else {
            let payload = try encoder.encode(record)
            // The stored object encloses the full outgoing value. Only run an
            // exact wire-size check when the envelope could exceed the limit.
            if pending && payload.count > 1024 * 1024 { try row.value?.checkSize() }
            try db.put(record.slot, payload, pending: pending)
        }
        guard cached != nil else { return }
        if pending != (prior.mutation != nil) { cached?.pending += pending ? 1 : -1 }
        guard prior.value != row.value else { return }
        switch row.table {
        case "papers":
            cached?.entryRevision = UUID()
            if case .paper(let entry) = row.value { cached?.entries[row.key] = entry }
            else { cached?.entries.removeValue(forKey: row.key) }
        case "queries":
            cached?.queries.removeAll { $0.id == row.key }
            if case .query(let query) = row.value { cached?.queries.append(query) }
        case "translations":
            cached?.translations.removeAll { $0.key == row.key }
            if case .translation(let text) = row.value { cached?.translations.append(text) }
        default: cached = nil
        }
    }

    /// No suspension inside a transaction. Discard any in-memory edits if
    /// the disk write or the final SQLite commit fails.
    private func transaction<T>(_ body: () throws -> T) throws -> T {
        do { return try db.transaction(body) }
        catch { cached = nil; pdfs.invalidate(); throw error }
    }

    // Device-only metadata. Kept outside synchronized rows, exports and the outbox.
    public func pdfFiles() throws -> [PDFFile] { try pdfs.list() }

    /// The caller has checked the staged bytes, PDF structure and grant.
    /// Without staging, only an existing identical copy can gain a review.
    public func installPDF(_ file: PDFFile, from staging: URL? = nil) throws -> PDFFile {
        try pdfs.migrate()
        return try transaction { try pdfs.install(file, from: staging) }
    }

    public func associatePDF(_ file: PDFFile, with paper: Paper, replacing prior: String?) throws -> PDFFile {
        try pdfs.migrate()
        return try transaction { try pdfs.associate(file, with: paper, replacing: prior) }
    }

    public func removePDF(_ file: PDFFile) throws { try pdfs.remove(file) }

    /// Never commit the screen-local zoom separately from the page shared
    /// with other devices. Imported files without a paper stay local.
    @discardableResult
    public func saveReading(_ file: PDFFile, viewport: ReadingViewport, at: Int, card: Paper?, snapshot: String) throws -> Bool {
        try pdfs.migrate()
        return try transaction {
            guard let current = try pdfs.record(file, viewport: viewport, at: at) else { return false }
            if let card {
                guard card.id == current.origin.paper else { throw LibraryError.invalid }
                let copy = current.origin.task.map {
                    PDFPosition.Copy(id: $0, kind: current.origin.kind.rawValue, point: viewport.point)
                }
                let next = PDFPosition(sha256: current.source, page: current.sourcePage(for: viewport.page), at: at,
                                       first: current.origin.first, last: current.origin.last, copy: copy)
                try change(card: card, snapshot: snapshot, refreshCard: false) {
                    $0.opened = max($0.opened, at)
                    $0.pdfPosition = $0.pdfPosition?.merged(with: next) ?? next
                }
            }
            return true
        }
    }

    public func requiresSyncReview() throws -> Bool {
        try db.get("local/syncReview") != nil
    }

    public func setSyncReview(_ required: Bool) throws {
        guard owner != nil else { throw LibraryError.wrongAccount }
        if required { try db.put("local/syncReview", Data([1])) }
        else { try db.delete("local/syncReview") }
    }

    public func comparison() throws -> LibraryCheck? {
        guard let bytes = try db.get("local/comparison") else { return nil }
        let value = try decoder.decode(LibraryCheck.self, from: bytes)
        guard value.valid else { throw LibraryError.invalid }
        return value
    }

    public func saveComparison(_ value: LibraryCheck?) throws {
        guard let value else { return try db.delete("local/comparison") }
        guard value.valid else { throw LibraryError.invalid }
        try db.put("local/comparison", encoder.encode(value))
    }

    public func verify() throws -> LibrarySnapshot {
        try db.verify()
        cached = nil
        pdfs.invalidate()
        let state = try snapshot()
        for entry in state.entries.values { try LibraryValue.paper(entry).checked() }
        for saved in state.queries { try LibraryValue.query(saved).checked() }
        for text in state.translations { try LibraryValue.translation(text).checked() }
        return state
    }

    public func snapshot() throws -> LibrarySnapshot {
        if let cached { return cached }
        var result = LibrarySnapshot()
        try db.scan("WHERE slot LIKE 'papers/%' OR slot LIKE 'queries/%' OR slot LIKE 'translations/%'") { slot, data, pending in
            let row = try decodeRow(data, slot: slot, pending: pending)
            if row.mutation != nil { result.pending += 1 }
            switch row.value {
            case .paper(let value): result.entries[value.id] = value
            case .query(let value): result.queries.append(value)
            case .translation(let value): result.translations.append(value)
            case nil: break
            }
            return true
        }
        try db.scan("WHERE slot LIKE 'dispute/%'") { slot, data, pending in
            guard !pending else { throw LibraryError.invalid }
            result.conflicts.append(try decodeDispute(data, slot: slot))
            return true
        }
        cached = result
        return result
    }

    @discardableResult
    public func change(card: Paper, snapshot: String, _ edit: @Sendable (inout LibraryEntry) throws -> Void) throws -> LibraryEntry {
        try change(card: card, snapshot: snapshot, refreshCard: true, edit)
    }

    @discardableResult
    private func change(card: Paper, snapshot: String, refreshCard: Bool,
                        _ edit: @Sendable (inout LibraryEntry) throws -> Void) throws -> LibraryEntry {
        var current = try row("papers", card.id)
        var entry = LibraryEntry(card: card, snapshot: snapshot)
        if case .paper(let old) = current.value {
            entry = old
            // A PDF visit may use an older card than a concurrent sync.
            // Keep the actual saved metadata and its abstract anchor together.
            if refreshCard && entry.snapshot != snapshot {
                entry.snapshot = snapshot
                entry.card = card.libraryCard
                entry.position = nil
                entry.searchId = nil
            }
        }
        try edit(&entry)
        guard entry.id == card.id else { throw LibraryError.invalid }
        if current.value != .paper(entry) {
            let prior = current
            current.edit(.paper(entry), sync: owner != nil)
            try write(current, over: prior)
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
        try transaction {
            try save(.query(next))
            let recent = (state.queries.filter { $0.id != id } + [next])
                .filter { !$0.pinned }.sorted { ($0.at, $0.id) > ($1.at, $1.id) }
            for old in recent.dropFirst(20) { try remove(.query(old)) }
        }
    }

    public func clearHistory() throws {
        let state = try snapshot()
        try pdfs.migrate()
        try transaction {
            try pdfs.clear { _ in true }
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
        let prior = current
        current.edit(value, sync: owner != nil)
        try write(current, over: prior)
    }

    public func remove(_ value: LibraryValue) throws {
        var current = try row(value.table, value.key)
        guard current.value == value else { throw LibraryError.conflict }
        let prior = current
        current.edit(nil, sync: owner != nil)
        try write(current, over: prior)
    }

    public func importMissing(_ values: [LibraryValue]) throws -> Int {
        try transaction {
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

    // Keep mutation IDs and the fields they could have changed until
    // this base advances. Older receipts saved only IDs. Neither type
    // of receipt contains a second copy of a superseded draft.
    private struct Submissions: Codable {
        let base: Int
        var ids = Set<String>()
        var attempted: [String]?
    }

    private func submissions(_ slot: String, base: Int) throws -> Submissions {
        if let bytes = try db.get(slot) {
            let prior = try decoder.decode(Submissions.self, from: bytes)
            if prior.base == base { return prior }
        }
        return Submissions(base: base)
    }

    public func batch() throws -> SyncBatch {
        guard owner != nil else { throw LibraryError.wrongAccount }
        return try db.transaction {
            let batch = try queuedBatch()
            for (edit, base) in batch {
                let slot = "local/sent/" + edit.table + "/" + edit.key
                var sent = try submissions(slot, base: edit.base)
                if sent.ids.insert(edit.mutation).inserted {
                    sent.attempted = try Reconciliation.fields(edit, base: base, prior: sent.attempted ?? [])
                    try db.put(slot, encoder.encode(sent))
                }
            }
            return SyncBatch(cursor: try cursor(), edits: batch.map(\.edit))
        }
    }

    private func queuedBatch() throws -> [(edit: SyncBatch.Edit, base: LibraryValue?)] {
        var edits = [(SyncBatch.Edit, LibraryValue?)]()
        var total = 0
        try db.scan("WHERE pending=1 ORDER BY rowid LIMIT 100") { slot, data, pending in
            let current = try decodeRow(data, slot: slot, pending: pending)
            guard let mutation = current.mutation else { throw LibraryError.invalid }
            let edit = SyncBatch.Edit(table: current.table, key: current.key, mutation: mutation,
                                      base: current.revision, value: current.value)
            let size = try encoder.encode(edit).count
            if total + size > 1_400_000 {
                if edits.isEmpty { throw LibraryError.oversized }
                return false
            }
            total += size + 1
            edits.append((edit, current.shadow))
            return true
        }
        return edits
    }

    /// Apply one page, including receipts and cursor, in a single durable transaction.
    /// If the user edited while a request was in flight, acknowledge only what was sent.
    public func apply(_ result: SyncResult, sent: SyncBatch, owner expected: String) throws {
        guard owner == expected else { throw LibraryError.wrongAccount }
        let incoming = try result.validated(for: sent)
        // An unreadable legacy index must not block unrelated notes.
        // A clear, however, cannot advance the cursor without the index.
        let migration = Result { try pdfs.migrate() }
        try transaction {
            var forgotten = [String: PDFIndex.Removal]()
            guard try cursor() == sent.cursor else { throw LibraryError.invalid }
            for remote in incoming {
                var current = try row(remote.table, remote.key)
                if current.revision >= remote.revision { continue }
                let prior = current
                let slot = "local/sent/" + current.slot
                if let mutation = current.mutation, mutation != remote.mutation {
                    let sent = try submissions(slot, base: current.revision)
                    if !sent.ids.contains(remote.mutation) {
                        let merged = try Reconciliation.resolve(table: current.table, base: current.shadow,
                                                                 local: current.value, remote: remote.value,
                                                                 unconfirmed: sent.ids.contains { $0 != mutation },
                                                                 attempted: sent.attempted ?? [])
                        if merged.conflict {
                            let item = LibraryConflict(id: mutation, table: current.table, key: current.key,
                                                       local: current.value, remote: remote.value)
                            try db.put("dispute/" + mutation, encoder.encode(item))
                            cached?.conflicts.append(item)
                        }
                        current.edit(merged.value, sync: merged.changed)
                    }
                } else { current.edit(remote.value, sync: false) }
                if prior.mutation != nil { try db.delete(slot) }
                current.revision = remote.revision
                current.shadow = remote.value
                if let removed = PDFIndex.Removal(from: prior.value, to: current.value,
                                                  base: prior.shadow, incoming: remote.value) {
                    forgotten[current.key] = removed
                }
                try write(current, over: prior)
            }
            if !forgotten.isEmpty {
                try migration.get()
                try pdfs.clear { file in
                    guard let paper = file.origin.paper else { return false }
                    return forgotten[paper]?.includes(file) == true
                }
            }
            try db.put("cursor", encoder.encode(result.cursor))
        }
    }

    public enum Resolution: String, Sendable {
        case keepCurrent, useLocal = "use_local", combineNotes = "combine_notes"
    }

    public func resolve(_ dispute: LibraryConflict, choosing action: Resolution) throws {
        let migration = Result { try pdfs.migrate() }
        try transaction {
            let slot = "dispute/" + dispute.id
            guard let data = try db.get(slot) else { throw LibraryError.conflict }
            let stored = try decodeDispute(data, slot: slot)
            guard stored == dispute else { throw LibraryError.conflict }
            if action != .keepCurrent {
                var current = try row(dispute.table, dispute.key)
                let result = try stored.applying(action, to: current.value, at: Int(Date().timeIntervalSince1970 * 1000))
                guard !result.conflict else { throw LibraryError.conflict }
                if result.changed {
                    let prior = current
                    current.edit(result.value, sync: true)
                    if let removed = PDFIndex.Removal(from: prior.value, to: current.value) {
                        try migration.get()
                        try pdfs.clear { $0.origin.paper == current.key && removed.includes($0) }
                    }
                    try write(current, over: prior)
                }
            }
            try db.delete(slot)
            cached?.conflicts.removeAll { $0.id == dispute.id }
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
        try transaction {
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
        try db.scan("WHERE slot LIKE 'summary/%'") { _, data, _ in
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
        return try transaction {
            guard try db.get("summary/" + job) != nil else { return false }
            if let record { try saveTranslation(record) }
            try db.delete("summary/" + job)
            return true
        }
    }

    public func receipts() throws -> [Data] {
        var items = [Data]()
        try db.scan("WHERE slot LIKE 'operation/%'") { _, data, _ in items.append(data); return true }
        return items
    }
}
