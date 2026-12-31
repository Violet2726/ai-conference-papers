import Foundation
import Observation
import PapersCore

struct PendingOperation: Codable, Identifiable, Sendable {
    let id, kind, instance: String
    let created: Date
}

struct OperationResult: Decodable, Sendable {
    let id: String?
    let kind, state: String
    let task: TranslationJob?
    let upload: Upload?
}

@MainActor @Observable
final class TranslationCenter {
    private struct Snapshot: Decodable {
        let client_id: String
        let account: Account
        let features: Features
        let models: [CloudModel]
        let uploads: [Upload]
        let active, recent: [TranslationJob]
        let removed: [String]
    }
    private struct History: Decodable {
        let items: [TranslationJob]
        let next_cursor: String?
    }

    let cloud: Cloud
    let store: LibraryStore
    private(set) var models = [CloudModel]()
    private(set) var uploads = [Upload]()
    private(set) var jobs = [TranslationJob]()
    private(set) var features: Features?
    private(set) var pending = [PendingOperation]()
    private(set) var refreshing = false
    @ObservationIgnored private var refreshTask: Task<Account?, Error>?
    private(set) var working = false
    private(set) var more = false
    private var cursor: String?
    private var revision = 0
    private(set) var waiting = Set<String>()
    @ObservationIgnored var inFlight = [String: Task<TextArtifact, Error>]()
    var alert: String?
    var updated: Date?

    init(cloud: Cloud, store: LibraryStore) {
        self.cloud = cloud
        self.store = store
    }

    func job(_ id: String) -> TranslationJob? { jobs.first { $0.id == id } }
    var current: [TranslationJob] { jobs.filter(\.active) }
    var history: [TranslationJob] { jobs.filter { !$0.active } }

    private func record(_ job: TranslationJob) throws {
        let value = try job.checked()
        if let index = jobs.firstIndex(where: { $0.id == value.id }) { jobs[index] = value }
        else { jobs.insert(value, at: 0) }
        revision += 1
    }

    private func loadPending() async throws {
        waiting = try await store.summariesToCollect()
        pending = try await store.receipts().map { try JSONDecoder().decode(PendingOperation.self, from: $0) }
            .sorted { $0.created < $1.created }
    }

    @discardableResult
    func refresh() async throws -> Account? {
        if let refreshTask { return try await refreshTask.value }
        guard !working, let owner = store.owner else { return nil }
        refreshing = true
        let task = Task { try await fetchChanges(owner: owner) }
        refreshTask = task
        defer { refreshing = false; refreshTask = nil }
        return try await task.value
    }

    private func fetchChanges(owner: String) async throws -> Account? {
        let ticket = revision
        try await loadPending()
        let changes: Snapshot
        // The session endpoint also accepts IDs that are no longer in the
        // latest history page. Empty versions request their full state.
        var watch = [String: String]()
        for row in jobs.prefix(500) { watch[row.id] = row.token }
        for id in waiting where watch[id] == nil { watch[id] = "" }
        if watch.isEmpty {
            changes = try await cloud.request(.translation, "session")
        } else {
            changes = try await cloud.post(.translation, "session", ["watch": watch])
        }
        guard changes.account.id == owner, changes.client_id == owner else { throw LibraryError.wrongAccount }
        guard changes.features.compatible, changes.models.allSatisfy(\.valid), changes.uploads.allSatisfy(\.valid) else {
            throw TranslationError.invalid
        }
        var next = [String: TranslationJob]()
        for job in jobs { next[job.id] = job }
        for id in changes.removed {
            guard watch[id] != nil else { throw TranslationError.invalid }
            next[id] = nil
        }
        var seen = Set(changes.removed)
        for row in changes.active + changes.recent {
            guard seen.insert(row.id).inserted else { throw TranslationError.invalid }
            next[row.id] = try row.checked()
        }
        guard ticket == revision && !working else { return nil }
        let first = features == nil
        features = changes.features
        models = changes.models
        uploads = changes.uploads
        jobs = next.values.sorted { ($0.created_at, $0.id) > ($1.created_at, $1.id) }
        if first || changes.removed.contains(cursor ?? "") {
            // A watched old job must not move the cursor past unseen pages.
            cursor = history.prefix(40).last?.id
            more = history.count >= 40
        }
        updated = Date()
        alert = nil
        for id in changes.removed where waiting.contains(id) { try await finish(id) }
        return changes.account
    }

    func poll(_ workspace: Workspace) async {
        guard !working, !refreshing, workspace.online else { return }
        do {
            if let user = try await refresh() { try await workspace.accept(user) }
            for id in waiting.sorted() {
                try Task.checkCancellation()
                guard let job = job(id), !job.active else { continue }
                if !job.readable || !job.summary {
                    try await finish(id)
                    continue
                }
                do {
                    let text = try await text(for: job)
                    try await workspace.storeText(text, from: job, automatically: true)
                } catch TranslationError.source {
                    // A new catalog may have replaced the source. Keep the
                    // cloud item available, without attaching it to other text.
                    try await finish(id)
                    alert = "有一份译文的原文已变更，请在任务中核对。"
                } catch {
                    if let error = error as? CloudError, error.needsLogin { throw error }
                    if !Task.isCancelled { alert = error.localizedDescription }
                }
            }
        } catch {
            if Task.isCancelled { return }
            if let error = error as? CloudError, error.needsLogin { workspace.expired = true }
            alert = error.localizedDescription
        }
    }

    @discardableResult
    func finish(_ id: String, saving record: Translation? = nil) async throws -> Bool {
        let consumed = try await store.finishSummary(id, saving: record)
        waiting.remove(id)
        return consumed
    }

    func earlier() async throws {
        guard let cursor, more, !working else { return }
        working = true
        defer { working = false }
        let result: History = try await cloud.request(.translation, "translations",
            params: [URLQueryItem(name: "cursor", value: cursor)])
        let older = try result.items.map { try $0.checked() }
        var known = Set(jobs.map(\.id))
        jobs += older.filter { known.insert($0.id).inserted }
        jobs.sort { ($0.created_at, $0.id) > ($1.created_at, $1.id) }
        self.cursor = result.next_cursor
        more = self.cursor != nil
        revision += 1
    }

    func load(_ id: String) async throws {
        guard UUID(uuidString: id) != nil else { throw TranslationError.invalid }
        let ticket = revision
        let item: TranslationJob = try await cloud.request(.translation, "translations/" + id)
        guard item.id == id else { throw TranslationError.invalid }
        if revision == ticket { try record(item) }
    }

    func change(_ item: TranslationJob, action: String) async throws {
        guard ["keep", "cancel", "delete"].contains(action) else { throw TranslationError.invalid }
        let path = "translations/" + item.id
        if action == "delete" {
            let _: EmptyReply = try await cloud.request(.translation, path, method: "DELETE")
            jobs.removeAll { $0.id == item.id }
            if cursor == item.id { cursor = history.prefix(40).last?.id }
            revision += 1
            if waiting.contains(item.id) { try await finish(item.id) }
        } else {
            let changed: TranslationJob = try await cloud.request(.translation, path + "/" + action, method: "POST")
            guard changed.id == item.id else { throw TranslationError.invalid }
            try record(changed)
        }
    }

    func updateModels(_ rows: [CloudModel]) throws {
        guard rows.allSatisfy(\.valid) else { throw TranslationError.model }
        models = rows
        revision += 1
    }

    func track(_ upload: Upload) throws {
        guard upload.valid else { throw TranslationError.invalid }
        uploads.removeAll { $0.id == upload.id }
        uploads.insert(upload, at: 0)
        revision += 1
    }

    func updateUpload(_ upload: Upload, keep: Bool) async throws {
        let path = "uploads/" + upload.id
        if keep {
            let changed: Upload = try await cloud.request(.translation, path + "/keep", method: "POST")
            guard changed.id == upload.id, changed.sha256 == upload.sha256 else { throw TranslationError.source }
            try track(changed)
        } else {
            let _: EmptyReply = try await cloud.request(.translation, path, method: "DELETE")
            uploads.removeAll { $0.id == upload.id }
            revision += 1
        }
    }

    /// Only the operation ID and scope survive a crash. Never replay a chargeable request.
    func begin(_ kind: String) async throws -> PendingOperation {
        guard let features, !working else { throw CloudError.service("CLOUD_BUSY") }
        working = true
        do {
            try await loadPending()
            guard !pending.contains(where: { $0.kind == kind }) else { throw CloudError.unresolved }
            let op = PendingOperation(id: UUID().uuidString.lowercased(), kind: kind,
                                      instance: features.instance_id, created: Date())
            try await store.saveReceipt(op.id, bytes: JSONEncoder().encode(op))
            pending.append(op)
            return op
        } catch {
            working = false
            throw error
        }
    }

    func clear(_ operation: PendingOperation, following job: TranslationJob? = nil) async throws {
        let id = job?.summary == true ? job?.id : nil
        try await store.acknowledge(operation.id, followSummary: id)
        if id != nil { waiting = try await store.summariesToCollect() }
        pending.removeAll { $0.id == operation.id }
    }

    func endOperation() { working = false }

    @discardableResult
    func resolve(_ operation: PendingOperation) async throws -> OperationResult {
        guard features?.instance_id == operation.instance, UUID(uuidString: operation.id) != nil else {
            throw CloudError.unresolved
        }
        let result: OperationResult = try await cloud.post(.translation, "operations/\(operation.id)/resolve",
                                                           ["kind": operation.kind])
        guard result.kind == operation.kind else { throw TranslationError.invalid }
        switch result.state {
        case "accepted":
            if operation.kind == "translation" {
                guard let job = result.task, job.id == result.id else { throw TranslationError.invalid }
                try record(job)
            } else if let file = result.upload {
                guard file.id == result.id else { throw TranslationError.invalid }
                try track(file)
            } else {
                guard let id = result.id, UUID(uuidString: id) != nil else { throw TranslationError.invalid }
                let item: Upload = try await cloud.request(.translation, "uploads/" + id, method: "POST")
                guard item.id == id else { throw TranslationError.invalid }
                try track(item)
            }
        case "removed", "not_accepted": break
        default: throw CloudError.unresolved
        }
        try await clear(operation, following: result.task)
        return result
    }

    func submit(_ request: TranslationRequest) async throws -> TranslationJob {
        let op = try await begin("translation")
        defer { endOperation() }
        do {
            let created: TranslationJob = try await cloud.post(.translation, "translations", request, key: op.id)
            try record(created)
            try await clear(op, following: created)
            return created
        } catch {
            guard let receipt = try? await resolve(op) else { throw CloudError.unresolved }
            if let job = receipt.task { return job }
            throw error
        }
    }
}
