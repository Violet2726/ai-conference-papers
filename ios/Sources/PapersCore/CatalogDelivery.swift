import Foundation

public struct CatalogPlan: Sendable {
    public enum Source: Sendable { case current, latest, interrupted }

    public struct Estimate: Sendable {
        public let bytes: Int
        public let download: Int
        public let shared: Int
    }

    struct Layout: Decodable, Sendable {
        let shared, pages: [CatalogBlock]
        let editions: [[Int]]
    }

    let base: String
    let version: CatalogManifest
    let layout: Layout
    let stored: [String: Int]
    public var info: CatalogInfo { version.info }
    public var changesVersion: Bool { info.snapshot != base }

    init(base: String, version: CatalogManifest, layout: Layout, stored: [String: Int]) throws {
        guard layout.pages.count == layout.editions.count,
              layout.editions.allSatisfy({ !$0.isEmpty && $0.allSatisfy(version.info.editions.indices.contains) })
        else { throw CatalogError.integrity }
        self.base = base
        self.version = version
        self.layout = layout
        self.stored = stored
    }

    /// A detail page can straddle edition boundaries. Never count it twice.
    func blocks(_ editions: Set<String>) -> [CatalogBlock] {
        guard !editions.isEmpty else { return [] }
        let selected = info.editions.map { editions.contains($0.key) }
        var blocks = layout.shared
        for (page, members) in zip(layout.pages, layout.editions) where members.contains(where: { selected[$0] }) {
            blocks.append(page)
        }
        var seen = Set<String>()
        return blocks.filter { seen.insert($0.sha256).inserted }
    }

    public func estimate(_ editions: Set<String>) -> Estimate {
        var total = 0, missing = 0
        for block in blocks(editions) {
            total += block.bytes
            if stored[block.sha256] != block.bytes { missing += block.bytes }
        }
        return Estimate(bytes: total, download: missing,
                        shared: editions.isEmpty ? 0 : layout.shared.reduce(0) { $0 + $1.bytes })
    }
}

extension Catalog {
    public func storage() throws -> CatalogStorage {
        guard !retired else { throw CatalogDeliveryError.outdated }
        return try disk.status()
    }

    public func savedEditions() -> Set<String> { disk.state.current.editions }

    private func version(for source: CatalogPlan.Source, cellular: Bool) async throws -> CatalogManifest {
        switch source {
        case .current: return manifest
        case .interrupted:
            guard let pending = disk.state.pending else { throw CatalogDeliveryError.outdated }
            return try pending.checked(allowFixture: info.synthetic)
        case .latest:
            let pin = try await publication(cellular)
            if pin.snapshot == info.snapshot {
                guard pin.release == info.release else { throw CatalogError.integrity }
                return manifest
            }
            let path = "snapshots/" + pin.snapshot + "/manifest.json"
            return try CatalogManifest(await transport.read(path, 2 << 20, cellular), pin: pin)
        }
    }

    /// Preparing the picker reads small directories, never a complete term
    /// index or an abstract. The previous catalog remains searchable.
    public func plan(_ source: CatalogPlan.Source = .current, cellular: Bool = false) async throws -> CatalogPlan {
        try await beginRead()
        defer { endRead() }
        let target = try await version(for: source, cellular: cellular)
        let engine = try CatalogEngine(target)
        let layout: CatalogPlan.Layout
        do { layout = try engine.call(.init(op: "plan")) }
        catch let need as CatalogEngine.Missing {
            try await supply(need.blocks, to: engine, snapshot: target.info.snapshot, cellular: cellular)
            layout = try engine.call(.init(op: "plan"))
        }
        try Task.checkCancellation()
        return try CatalogPlan(base: info.snapshot, version: target, layout: layout,
                               stored: disk.reusable())
    }

    /// Publish the receipt only once every object is durable and verified.
    /// The pending receipt protects both newly downloaded and reused blocks.
    /// Progress covers only bytes missing after the local check. A final
    /// (total, total), including (0, 0), begins verification of the full set.
    public func install(_ plan: CatalogPlan, editions: Set<String>, cellular: Bool = false,
                        progress: (@Sendable (Int, Int) async -> Void)? = nil) async throws -> Catalog {
        guard !updating else { throw CatalogDeliveryError.busy }
        guard !retired, plan.base == info.snapshot, !plan.info.synthetic || info.synthetic,
              editions.isSubset(of: plan.info.editions.map(\.key)) else { throw CatalogDeliveryError.outdated }
        if let pending = disk.state.pending, pending.editions != editions || pending.snapshot != plan.info.snapshot {
            throw CatalogDeliveryError.busy
        }
        updating = true
        defer { endUpdate() }
        let blocks = plan.blocks(editions)
        let next = CatalogSelection(plan.version, editions: editions, blocks: blocks)
        let previous = disk.state.current
        try Task.checkCancellation()
        var required = 0
        var missing = [CatalogBlock]()
        // A warm installation can otherwise hold the actor through both
        // scans of several thousand files without a single suspension.
        for (index, block) in blocks.enumerated() {
            if index.isMultiple(of: 64) { await Task.yield() }
            try Task.checkCancellation()
            if try !disk.has(block) {
                missing.append(block)
                required += ((block.bytes + 4095) / 4096) * 4096
            }
        }
        let space = disk.available
        if required > 0, space >= 0, required > space { throw CatalogDeliveryError.space }
        if !blocks.isEmpty {
            try disk.publish(CatalogState(current: previous, pending: next))
            try await fetchMissing(missing, snapshot: next.snapshot, cellular: cellular, progress: progress)
            for (index, block) in blocks.enumerated() {
                if index.isMultiple(of: 64) { await Task.yield() }
                try Task.checkCancellation()
                try disk.audit(block)
            }
        }
        try await prepareCommit()
        let committed = CatalogState(current: next)
        let replacement = plan.changesVersion
            ? try Catalog(directory: disk.root, manifest: plan.version, transport: transport, activating: committed)
            : self
        try Task.checkCancellation()
        try disk.publish(committed)
        retired = plan.changesVersion
        resetEngine()
        // A failed deletion only leaves reclaimable cache. It cannot roll
        // back a published version or touch the user's private library.
        try? disk.remove(previous.hashes)
        try? disk.trim()
        return replacement
    }

    public func discardInterrupted() throws {
        try ensureIdle()
        guard let pending = disk.state.pending else { return }
        try disk.publish(CatalogState(current: disk.state.current))
        try disk.remove(pending.hashes)
    }

    public func clearCache() throws {
        try ensureIdle()
        resetEngine()
        try disk.trim(clear: true)
    }

    public func removeDownloads() throws {
        try ensureIdle()
        try disk.publish(CatalogState(current: CatalogSelection(manifest)))
        resetEngine()
        try disk.trim(clear: true)
    }

    /// An integrity check is strictly local. Never trigger a repair download
    /// or require connectivity merely to check a private library.
    public func verify() throws {
        try ensureIdle()
        let current = disk.state.current
        guard !disk.damaged else { throw CatalogError.integrity }
        if current.editions.isEmpty { return }
        let engine = try CatalogEngine(manifest)
        let layout: CatalogPlan.Layout
        do { layout = try engine.call(.init(op: "plan")) }
        catch let need as CatalogEngine.Missing {
            for block in need.blocks {
                try engine.feed(block, disk.audit(block))
            }
            layout = try engine.call(.init(op: "plan"))
        }
        let local = try CatalogPlan(base: info.snapshot, version: manifest, layout: layout, stored: [:])
        let blocks = local.blocks(current.editions)
        guard current.hashes == Set(blocks.map(\.sha256)),
              current.bytes == blocks.reduce(0, { $0 + $1.bytes }) else { throw CatalogError.integrity }
        var damaged = false
        for block in blocks {
            try Task.checkCancellation()
            do { try disk.audit(block) }
            catch CatalogError.integrity { damaged = true }
        }
        if damaged { throw CatalogError.integrity }
    }
}
