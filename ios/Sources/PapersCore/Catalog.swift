import Foundation

public struct CatalogInfo: Sendable {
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
}

public enum CatalogError: LocalizedError, Equatable {
    case integrity, missing, ambiguous([String]), invalid(String)
    public var errorDescription: String? {
        switch self {
        case .integrity: "论文数据未通过完整性验证。请在「论文数据」中重新校验并修复。"
        case .missing: "这个标识不在当前目录中。"
        case .ambiguous(let ids): "匹配多篇论文，请使用论文 ID：" + ids.joined(separator: "、")
        case .invalid(let reason): reason
        }
    }
}

public actor Catalog {
    public nonisolated let info: CatalogInfo
    let manifest: CatalogManifest
    let disk: CatalogDisk
    var engine: CatalogEngine
    let transport: CatalogTransport
    var updating = false
    var retired = false
    private(set) var readers = 0
    var pendingEviction = false
    private struct Transfer {
        let id: UUID
        let task: Task<Void, Never>
        var users: [UUID: CheckedContinuation<Void, Error>]
    }
    private var transfers = [String: Transfer]()
    private var published: CatalogManifest.Pin?

    public init(directory: URL, seed: URL) throws {
        try self.init(directory: directory, manifest: CatalogManifest(Data(contentsOf: seed)), transport: .web)
    }

    init(directory: URL, manifest: CatalogManifest, transport: CatalogTransport, activating: CatalogState? = nil) throws {
        let started = ContinuousClock.now
        let disk = try CatalogDisk(root: directory, seed: manifest, activating: activating)
        LocalTiming.report("Catalog storage", since: started)
        let current = disk.state.current
        let version = current.snapshot == manifest.info.snapshot ? manifest : try current.checked(allowFixture: manifest.info.synthetic)
        self.info = version.info
        self.disk = disk
        self.manifest = version
        self.engine = try CatalogEngine(version)
        self.transport = transport
    }

    func resetEngine() {
        if let fresh = try? CatalogEngine(manifest) { engine = fresh }
    }

    // Once a download is verified, let in-flight lookups finish against
    // their original snapshot. New requests wait only for this final handoff,
    // never for the network transfer itself.
    private struct Handoff {
        let id: UUID
        var ready: CheckedContinuation<Void, Never>?
        var waiting = [UUID: CheckedContinuation<Void, Never>]()
    }
    private var handoff: Handoff?

    var waiting: (downloads: Int, handoff: Int?) {
        (transfers.values.reduce(0) { $0 + $1.users.count }, handoff?.waiting.count)
    }

    func beginRead() async throws {
        while handoff != nil {
            try Task.checkCancellation()
            let id = UUID()
            await withTaskCancellationHandler {
                await withCheckedContinuation { handoff?.waiting[id] = $0 }
            } onCancel: {
                Task { await self.cancelRead(id) }
            }
        }
        try Task.checkCancellation()
        guard !retired else { throw CatalogDeliveryError.outdated }
        readers += 1
    }

    private func cancelRead(_ id: UUID) {
        handoff?.waiting.removeValue(forKey: id)?.resume()
    }

    func endRead() {
        readers -= 1
        if readers == 0 {
            if pendingEviction { releaseCaches() }
            handoff?.ready?.resume()
            handoff?.ready = nil
        }
        if !retired && !updating && readers == 0 { try? disk.trim() }
    }

    func prepareCommit() async throws {
        if readers > 0 {
            let id = UUID()
            await withTaskCancellationHandler {
                await withCheckedContinuation { handoff = Handoff(id: id, ready: $0) }
            } onCancel: {
                Task { await self.cancelCommit(id) }
            }
        }
        try Task.checkCancellation()
    }

    private func cancelCommit(_ id: UUID) {
        guard handoff?.id == id else { return }
        handoff?.ready?.resume()
        handoff?.ready = nil
    }

    func endUpdate() {
        updating = false
        let waiting = handoff?.waiting
        handoff = nil
        waiting?.values.forEach { $0.resume() }
    }

    func ensureIdle() throws {
        guard !retired else { throw CatalogDeliveryError.outdated }
        guard !updating, readers == 0 else { throw CatalogDeliveryError.busy }
    }

    private func leave(_ key: String, _ user: UUID) {
        guard let waiter = transfers[key]?.users.removeValue(forKey: user) else { return }
        if transfers[key]?.users.isEmpty == true {
            transfers.removeValue(forKey: key)?.task.cancel()
        }
        waiter.resume(throwing: CancellationError())
    }

    func publication(_ cellular: Bool) async throws -> CatalogManifest.Pin {
        let data = try await transport.read("catalog.json", 4096, cellular)
        guard let pin = try? JSONDecoder().decode(CatalogManifest.Pin.self, from: data),
              pin.snapshot.isDigest else { throw CatalogError.integrity }
        if let packs = pin.packs {
            struct Version: Decodable { let packs: Int }
            let supported: Version = try engine.call(.init(op: "version"))
            guard supported.packs == packs else { throw CatalogDeliveryError.unsupported }
        }
        published = pin
        return pin
    }

    private func isPacked(_ snapshot: String, cellular: Bool) async throws -> Bool {
        guard transport.site else { return false }
        if let published, published.snapshot == snapshot { return published.packs != nil }
        let pin = try await publication(cellular)
        guard pin.snapshot == snapshot else { throw CatalogDeliveryError.outdated }
        return pin.packs != nil
    }

    private func acquire(_ batch: CatalogBatch, snapshot: String, cellular: Bool) async throws {
        try Task.checkCancellation()
        guard !retired else { throw CatalogDeliveryError.outdated }
        if try batch.blocks.allSatisfy(disk.has) { return }
        let user = UUID()
        // An unmetered transfer never joins an unrestricted request.
        let path = "snapshots/" + snapshot + "/" + batch.path
        let key = "\(path)#\(batch.span)#\(cellular)"
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { waiter in
                if transfers[key] != nil {
                    transfers[key]?.users[user] = waiter
                    return
                }
                let task = Task {
                    await download(batch, path: path, cellular: cellular, key: key, id: user)
                }
                transfers[key] = Transfer(id: user, task: task, users: [user: waiter])
            }
        } onCancel: { Task { await self.leave(key, user) } }
        try Task.checkCancellation()
    }

    // Commit shared bytes once. A cancelled reader leaves independently,
    // even if the last network request takes time to acknowledge cancellation.
    private func download(_ batch: CatalogBatch, path: String, cellular: Bool, key: String, id: UUID) async {
        let response: Result<Data, Error>
        do {
            try Task.checkCancellation()
            response = .success(try await transport.send(path, batch.size, cellular, batch.range))
        } catch { response = .failure(error) }

        // A retry can already own the same range. A superseded response
        // must neither write to disk nor complete the new readers.
        guard transfers[key]?.id == id, let transfer = transfers.removeValue(forKey: key) else { return }
        let result = Result {
            guard !retired else { throw CatalogDeliveryError.outdated }
            try batch.store(response.get(), on: disk)
        }
        for waiter in transfer.users.values { waiter.resume(with: result) }
    }

    /// Apply back pressure before starting more transfers. A pause waits only
    /// for the requests currently in flight. Each accepted block survives a kill.
    func fetchMissing(_ blocks: [CatalogBlock], snapshot: String, cellular: Bool,
                      progress: (@Sendable (Int, Int) async -> Void)? = nil) async throws {
        try Task.checkCancellation()
        guard !retired else { throw CatalogDeliveryError.outdated }
        // Both callers already checked the local bytes. A concurrent lookup
        // can still fill a missing batch before acquire starts its request.
        var seen = Set<String>()
        let missing = blocks.filter { seen.insert($0.sha256).inserted }
        let total = missing.reduce(0) { $0 + $1.bytes }
        await progress?(0, total)
        try Task.checkCancellation()
        if missing.isEmpty { return }
        let packed = missing.contains(where: { $0.pack != nil }) ? try await isPacked(snapshot, cellular: cellular) : false
        let batches = try CatalogBatch.group(missing, packed: packed)
        try await withThrowingTaskGroup(of: Int.self) { group in
            var next = 0, running = 0, completed = 0, notified = 0
            while next < batches.count || running > 0 {
                try Task.checkCancellation()
                while running < 6 && next < batches.count {
                    let batch = batches[next]
                    group.addTask {
                        try await self.acquire(batch, snapshot: snapshot, cellular: cellular)
                        return batch.span.count
                    }
                    running += 1
                    next += 1
                }
                if let bytes = try await group.next() {
                    running -= 1
                    completed += bytes
                    if completed == total || completed - notified >= 256 << 10 {
                        await progress?(completed, total)
                        notified = completed
                    }
                }
            }
        }
        guard !retired else { throw CatalogDeliveryError.outdated }
        try Task.checkCancellation()
    }

    public func paper(id: String) async throws -> Paper {
        try await beginRead()
        defer { endRead() }
        let found = try await papers([id])
        guard let paper = found.first else { throw CatalogError.missing }
        return paper
    }

    func papers(_ ids: [String]) async throws -> [Paper] {
        let groups: [[Int]] = try await request(.init(op: "lookup", keys: ids.map { "id:" + $0 }))
        let ordinals = groups.compactMap(\.first)
        guard ordinals.count == ids.count else { throw CatalogError.missing }
        let values = try await records(ordinals, detail: true)
        guard values.map(\.id) == ids else { throw CatalogError.integrity }
        return values
    }
}
