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
        let task: Task<Data, Error>
        var users = Set<UUID>()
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
        var waiting = [CheckedContinuation<Void, Never>]()
    }
    private var handoff: Handoff?

    func beginRead() async throws {
        while handoff != nil {
            try Task.checkCancellation()
            await withCheckedContinuation { handoff?.waiting.append($0) }
        }
        guard !retired else { throw CatalogDeliveryError.outdated }
        try Task.checkCancellation()
        readers += 1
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
        waiting?.forEach { $0.resume() }
    }

    func ensureIdle() throws {
        guard !retired else { throw CatalogDeliveryError.outdated }
        guard !updating, readers == 0 else { throw CatalogDeliveryError.busy }
    }

    private func leave(_ hash: String, _ user: UUID) {
        guard transfers[hash]?.users.remove(user) != nil, transfers[hash]?.users.isEmpty == true else { return }
        transfers.removeValue(forKey: hash)?.task.cancel()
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
        if batch.blocks.allSatisfy(disk.has) { return }
        let user = UUID()
        // An unmetered transfer never joins an unrestricted request.
        let path = "snapshots/" + snapshot + "/" + batch.path
        let key = "\(path)#\(batch.span)#\(cellular)"
        let task: Task<Data, Error>
        if let inFlight = transfers[key] { task = inFlight.task }
        else {
            let client = transport
            task = Task {
                try await client.send(path, batch.size, cellular, batch.range)
            }
            transfers[key] = Transfer(task: task)
        }
        transfers[key]?.users.insert(user)
        defer { leave(key, user) }
        let bytes = try await withTaskCancellationHandler {
            try await task.value
        } onCancel: { Task { await self.leave(key, user) } }
        try Task.checkCancellation()
        guard !retired else { throw CatalogDeliveryError.outdated }
        try batch.store(bytes, on: disk)
    }

    /// Apply back pressure before starting more transfers. A pause waits only
    /// for the requests currently in flight. Each accepted block survives a kill.
    func fetch(_ blocks: [CatalogBlock], snapshot: String? = nil, cellular: Bool = true,
               progress: (@Sendable (Int, Int) -> Void)? = nil) async throws {
        try Task.checkCancellation()
        guard !retired else { throw CatalogDeliveryError.outdated }
        let pin = snapshot ?? info.snapshot
        var seen = Set<String>(), missing = [CatalogBlock]()
        var total = 0, completed = 0
        for block in blocks where seen.insert(block.sha256).inserted {
            try Task.checkCancellation()
            total += block.bytes
            if disk.has(block) { completed += block.bytes }
            else { missing.append(block) }
        }
        progress?(completed, total)
        if missing.isEmpty { return }
        let packed = missing.contains(where: { $0.pack != nil }) ? try await isPacked(pin, cellular: cellular) : false
        let batches = try CatalogBatch.group(missing, packed: packed)
        try await withThrowingTaskGroup(of: Int.self) { group in
            var next = 0, running = 0, notified = completed
            while next < batches.count || running > 0 {
                try Task.checkCancellation()
                while running < 6 && next < batches.count {
                    let batch = batches[next]
                    group.addTask {
                        try await self.acquire(batch, snapshot: pin, cellular: cellular)
                        return batch.span.count
                    }
                    running += 1
                    next += 1
                }
                if let bytes = try await group.next() {
                    running -= 1
                    completed += bytes
                    if completed == total || completed - notified >= 256 << 10 {
                        progress?(completed, total)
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
