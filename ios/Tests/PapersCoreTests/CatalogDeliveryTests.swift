import Foundation
import Testing
@testable import PapersCore

/// A network boundary around the unmodified release. Offers, directory reads,
/// transfers and errors use the same paths as the public distribution.
private actor Delivery {
    let manifest: CatalogManifest
    private(set) var requested = [String]()
    private(set) var cellular = 0
    var remaining = Int.max
    var invalid: String?

    init() throws {
        manifest = try CatalogManifest(Data(contentsOf: source.appending(path: "manifest.json")))
    }

    func interrupt(after count: Int, corrupt: String? = nil) {
        remaining = count
        invalid = corrupt
        requested.removeAll()
        cellular = 0
    }

    nonisolated func open(in directory: URL, seed: CatalogManifest? = nil) throws -> Catalog {
        try Catalog(directory: directory, manifest: seed ?? manifest, transport: CatalogTransport(site: false) { path, limit, flag, _ in
            try await self.read(path, limit: limit, flag: flag)
        })
    }

    private func read(_ path: String, limit: Int, flag: Bool) throws -> Data {
        if flag { cellular += 1 }
        requested.append(path)
        if remaining == 0 { throw CatalogDeliveryError.offline }
        remaining -= 1
        if path == "catalog.json" { return try Data(contentsOf: source.deletingLastPathComponent().appending(path: "pin.json")) }
        let relative = path.split(separator: "/").dropFirst(2).joined(separator: "/")
        var data = try Data(contentsOf: source.appending(path: relative))
        guard data.count <= limit else { throw CatalogError.integrity }
        if relative == invalid { data[0] ^= 1 }
        return data
    }
}

@Test func reviewRetriesAtTheFailedPageAndKeepsBothKindsBoundToTheCheckedCatalog() async throws {
    let host = try Delivery()
    let root = TemporaryCatalog()
    let db = try host.open(in: root.url)
    let ids = ["acl-2023-short.133", "aaai-2023-25070"]
    let selected = Review(snapshot: db.info.snapshot, query: Query(), ids: ids)
    await host.interrupt(after: 0)
    await #expect(throws: CatalogDeliveryError.offline) { try await db.review(selected) }
    await host.interrupt(after: .max)
    let report = try await db.review(selected)
    let first = try await db.selection(in: report, limit: 1)
    #expect(first.total == ids.count && first.items.map(\.id) == [ids[0]])

    await host.interrupt(after: 0)
    await #expect(throws: CatalogDeliveryError.offline) {
        try await db.selection(in: report, offset: 1, limit: 1)
    }
    #expect(try await db.selection(in: report, limit: 1).items.map(\.id) == [ids[0]])
    await host.interrupt(after: .max)
    #expect(try await db.selection(in: report, offset: 1, limit: 1).items.map(\.id) == [ids[1]])

    let query = Query("retrieval")
    let all = try await db.review(Review(snapshot: db.info.snapshot, query: query))
    let reference = try await db.search(query, limit: 31, explaining: true)
    let page = try await db.selection(in: all, offset: 30, limit: 1)
    #expect(page.total == reference.total && page.items == Array(reference.items.suffix(1)))
    let last = try #require(page.items.first)
    #expect(page.evidence[last.id]?.matches.isEmpty == false)

    let input = try #require(String(data: host.manifest.data, encoding: .utf8))
    let newer = try CatalogManifest(Data(input.replacingOccurrences(of: host.manifest.info.release,
                                                                    with: "data-next").utf8))
    let next = try host.open(in: root.url.appending(path: "Next"), seed: newer)
    await host.interrupt(after: 0)
    for previous in [report, all] {
        await #expect(throws: Review.Problem.snapshot) { try await next.selection(in: previous) }
    }
    #expect(await host.requested.isEmpty)
}

@Test @MainActor func selectableEditionsRetainGlobalScoresAndSurviveAnInterruptedUpgrade() async throws {
    let host = try Delivery()
    let root = TemporaryCatalog()
    let directory = root.url.appending(path: "Directory")
    let db = try host.open(in: directory)
    let initial = try await db.storage()
    #expect(initial.offlineBytes == 0 && initial.cacheBytes == 0)
    #expect(await host.requested.isEmpty)
    let range: Set<String> = ["acl/2023"]
    let all = Set(db.info.editions.map(\.key))
    let plan = try await db.plan(.latest)
    let subset = plan.estimate(range), full = plan.estimate(all)
    #expect(subset.bytes < full.bytes && subset.shared == full.shared && subset.shared > 0)
    #expect(subset.download < subset.bytes)
    #expect(await host.requested.count == 5)

    await host.interrupt(after: 18)
    await #expect(throws: CatalogDeliveryError.offline) { _ = try await db.install(plan, editions: range) }
    let paused = try await db.storage()
    #expect(paused.editions.isEmpty && paused.interrupted == range && paused.readyBytes > 0)
    #expect(await host.cellular == 0)
    let received = Set(await host.requested.prefix(18))
    let resumed = try host.open(in: directory)
    await host.interrupt(after: Int.max)
    let next = try await resumed.plan(.interrupted)
    let remaining = subset.bytes - paused.readyBytes
    #expect(next.estimate(range).download == remaining)
    var progress = [Int]()
    let saved = try await resumed.install(next, editions: range) { @MainActor done, total in
        #expect(total == remaining)
        #expect(done > (progress.last ?? -1))
        progress.append(done)
    }
    #expect(progress.first == 0 && progress.last == remaining)
    let after = try await saved.storage()
    #expect(after.editions == range && after.interrupted == nil && !after.needsRepair)
    #expect(after.offlineBytes == subset.bytes)
    #expect(await host.cellular == 0)
    // A response may be cancelled just before its atomic write. Durable
    // requests are reused, even if several concurrent transfers were cancelled.
    #expect(received.subtracting(await host.requested).count >= 12)
    try await saved.clearCache()
    await host.interrupt(after: 0)

    let offline = try host.open(in: directory)
    let cached = try await offline.plan()
    progress.removeAll()
    _ = try await offline.install(cached, editions: range) { @MainActor done, total in
        #expect(total == 0)
        progress.append(done)
    }
    #expect(progress == [0])
    try await offline.verify()
    var q = Query("retrieval augmented generation")
    q.editions = ["acl/2023"]
    let page = try await offline.search(q, explaining: true)
    let installed = try #require(db.info.editions.first { $0.key == "acl/2023" })
    #expect(page.scope == installed.records && page.total == 5)
    #expect(page.items.first?.id == "acl-2023-short.133")
    let ref = try testCatalog()
    let expected = try await ref.search(q, explaining: true)
    #expect(expected.items == page.items)
    for row in page.items {
        #expect(page.evidence[row.id]?.matches == expected.evidence[row.id]?.matches)
    }
    let byYear = try await offline.counts(for: .years, in: q)
    #expect(byYear == ["2023": 5])
    #expect(try await offline.paper(id: "acl-2023-short.133").evidence?.source == "acl/2023")
    #expect(await host.requested.isEmpty)
    await #expect(throws: CatalogDeliveryError.offline) { _ = try await offline.paper(id: "aaai-2023-25070") }

    let additions = try await offline.plan()
    await host.interrupt(after: 12)
    await #expect(throws: CatalogDeliveryError.offline) { _ = try await offline.install(additions, editions: all) }
    #expect(try await offline.storage().editions == range)
    try await offline.verify()
    try await offline.discardInterrupted()
    #expect(try await offline.search(q).items == page.items)

    let library = try LibraryStore(directory: root.url.appending(path: "Library"))
    let card = try #require(page.items.first)
    try await library.change(card: card, snapshot: offline.info.snapshot) {
        $0.note = "keep annotations"
        $0.tags = ["evidence"]
        $0.saved = 31
        $0.version = 1
    }
    try await offline.removeDownloads()
    let cleared = try await offline.storage()
    #expect(cleared.editions.isEmpty && cleared.cacheBytes == 0 && cleared.offlineBytes == 0)
    let state = try await library.verify()
    #expect(state.entries[card.id]?.note == "keep annotations")
    #expect(state.entries[card.id]?.tags == ["evidence"])
}

@Test func unreadableCatalogPathDoesNotRequestAReplacementOrEraseAnUnknownDirectory() async throws {
    let host = try Delivery()
    let root = TemporaryCatalog()
    let db = try host.open(in: root.url)
    let plan = try await db.plan()
    let block = try #require(plan.layout.shared.first { $0.path.contains("search/terms/") })
    let occupied = root.url.appending(path: "blocks/" + block.sha256)
    let unrelated = occupied.appending(path: "keep.txt")
    try FileManager.default.createDirectory(at: occupied, withIntermediateDirectories: false)
    try Data("keep".utf8).write(to: unrelated)
    await host.interrupt(after: 0)
    await #expect(throws: CatalogDeliveryError.storage) {
        _ = try await db.install(plan, editions: ["acl/2023"])
    }
    #expect(await host.requested.isEmpty)
    #expect(!FileManager.default.fileExists(atPath: root.url.appending(path: "selection.json").path))
    // A prior release could already have recorded this key as pending.
    // A discard must never recurse through a non-file at the same path.
    let disk = try CatalogDisk(root: root.url, seed: host.manifest)
    #expect(throws: CatalogDeliveryError.storage) { try disk.remove([block.sha256]) }
    #expect(try Data(contentsOf: unrelated) == Data("keep".utf8))
}

@Test func catalogRejectsRedirectedStorageAndDistinguishesAnInvalidReceipt() throws {
    let host = try Delivery()
    let root = TemporaryCatalog()
    let files = FileManager.default
    let existing = root.url.appending(path: "existing")
    let objects = root.url.appending(path: "blocks")
    let receipt = root.url.appending(path: "selection.json")
    try files.createDirectory(at: existing, withIntermediateDirectories: true)
    try files.createSymbolicLink(at: objects, withDestinationURL: existing)
    #expect(throws: CatalogDeliveryError.storage) { _ = try host.open(in: root.url) }
    try files.removeItem(at: objects)
    try files.createDirectory(at: receipt, withIntermediateDirectories: false)
    #expect(throws: CatalogDeliveryError.storage) { _ = try host.open(in: root.url) }
    try files.removeItem(at: receipt)
    let truncated = Data("{".utf8)
    try truncated.write(to: receipt)
    let disk = try CatalogDisk(root: root.url, seed: host.manifest)
    #expect(try disk.status().needsRepair)
    #expect(try Data(contentsOf: receipt) == truncated)

    let key = host.manifest.info.snapshot
    let other = existing.appending(path: key)
    try Data("keep".utf8).write(to: other)
    try files.removeItem(at: objects)
    try files.createSymbolicLink(at: objects, withDestinationURL: existing)
    #expect(throws: CatalogDeliveryError.storage) { try disk.remove([key]) }
    #expect(try Data(contentsOf: other) == Data("keep".utf8))
}

@Test func editedBlockWithRestoredModificationDateIsReverified() throws {
    let host = try Delivery()
    let root = TemporaryCatalog()
    let disk = try CatalogDisk(root: root.url, seed: host.manifest)
    struct Roots: Decodable { let files: [CatalogBlock] }
    let files = try JSONDecoder().decode(Roots.self, from: host.manifest.data).files
    let block = try #require(files.first)
    var bytes = try Data(contentsOf: source.appending(path: block.path))
    try disk.store(bytes, as: block)
    let path = root.url.appending(path: "blocks/" + block.sha256)
    let stamp = Date(timeIntervalSince1970: 1_700_000_000)
    try FileManager.default.setAttributes([.modificationDate: stamp], ofItemAtPath: path.path)
    #expect(try disk.cached(block) == bytes)
    bytes[0] ^= 1
    try bytes.write(to: path)
    try FileManager.default.setAttributes([.modificationDate: stamp], ofItemAtPath: path.path)
    #expect(try disk.cached(block) == nil)
}

@Test func badDigestNeverPublishesAndUpdateCanBeResumedAfterRelaunch() async throws {
    let host = try Delivery()
    let root = TemporaryCatalog()
    let input = try #require(String(data: host.manifest.data, encoding: .utf8))
    let earlier = try CatalogManifest(Data(input.replacingOccurrences(of: host.manifest.info.release,
                                                                      with: "data-before-update").utf8))
    let db = try host.open(in: root.url, seed: earlier)
    let update = try await db.plan(.latest)
    #expect(update.changesVersion)
    let scope: Set<String> = ["acl/2023"]
    let block = try #require(update.layout.shared.first { $0.path.contains("search/terms/") })
    await host.interrupt(after: Int.max, corrupt: block.path)
    await #expect(throws: CatalogError.integrity) { _ = try await db.install(update, editions: scope) }
    let resumed = try host.open(in: root.url, seed: earlier)
    #expect(resumed.info.snapshot == earlier.info.snapshot)
    await host.interrupt(after: Int.max)
    let continuation = try await resumed.plan(.interrupted)
    let changed = try await resumed.install(continuation, editions: scope)
    #expect(changed.info.snapshot == host.manifest.info.snapshot)
    await #expect(throws: CatalogDeliveryError.outdated) { _ = try await resumed.search(Query()) }
    #expect(try host.open(in: root.url, seed: earlier).info.snapshot == changed.info.snapshot)
    let damage = root.url.appending(path: "blocks/" + block.sha256)
    var bytes = try Data(contentsOf: damage)
    bytes[0] ^= 1
    try bytes.write(to: damage)
    await host.interrupt(after: 0)
    await #expect(throws: CatalogError.integrity) { try await changed.verify() }
    #expect(await host.requested.isEmpty)
    #expect(try await changed.storage().needsRepair)
    let repair = try await changed.plan()
    #expect(repair.estimate(scope).download == block.bytes)
    await host.interrupt(after: Int.max)
    let repaired = try await changed.install(repair, editions: scope) { done, total in
        #expect(total == block.bytes)
        #expect(done == 0 || done == block.bytes)
    }
    #expect(await host.requested.count == 1)
    try await repaired.verify()
    #expect(try await !repaired.storage().needsRepair)

    // A known hash on disk is insufficient for the size estimate. A
    // truncated file should count as missing even before a full audit.
    try bytes.dropLast().write(to: damage)
    let truncated = try await repaired.plan()
    #expect(truncated.estimate(scope).download == block.bytes)
    #expect(await host.requested.count == 1)
    try FileManager.default.removeItem(at: damage)
    #expect(try await repaired.storage().needsRepair)
    let afterDeletion = try await repaired.plan()
    #expect(afterDeletion.estimate(scope).download == block.bytes)
    await host.interrupt(after: Int.max)
    let restored = try await repaired.install(afterDeletion, editions: scope)
    #expect(await host.requested.count == 1)
    try await restored.verify()
}

@Test func overlappingRequestsShareImmutableDownloads() async throws {
    let host = try Delivery()
    let root = TemporaryCatalog()
    let db = try host.open(in: root.url)
    #expect(await host.requested.isEmpty)
    try await withThrowingTaskGroup(of: Paper.self) { group in
        for _ in 0..<10 {
            group.addTask { try await db.paper(id: "acl-2023-short.133") }
        }
        for try await row in group { #expect(row.evidence?.source == "acl/2023") }
    }
    let paths = await host.requested
    #expect(paths.count == 4 && Set(paths).count == 4)
    #expect(paths.allSatisfy { !$0.contains("?") && !$0.contains("acl-2023-short.133") })
    #expect(try await db.storage().offlineBytes == 0)
    #expect(try await db.storage().cacheBytes > 0)
}

@Test func downloadedScopeCanOnlyRestrictTheQuery() {
    var query = Query("retrieval")
    query.author = "Lin"
    query.venues = ["acl"]
    query.years = [2023]
    let saved: Set<String> = ["acl/2023", "icml/2025"]
    var expected = query
    expected.editions = saved.sorted()
    #expect(query.restricted(to: saved) == expected)
    query.editions = ["acl/2024", "acl/2023"]
    expected.editions = ["acl/2023"]
    #expect(query.restricted(to: saved) == expected)
    #expect(query.restricted(to: ["neurips/2024"]) == nil)
    #expect(Query().restricted(to: []) == nil)
}

private func eventually(_ condition: () async -> Bool) async -> Bool {
    let deadline = ContinuousClock.now + .seconds(10)
    while ContinuousClock.now < deadline {
        if await condition() { return true }
        await Task.yield()
    }
    return false
}

@Test func lateCancelledResponseCannotFailAnActiveCatalogRetry() async throws {
    let host = try Delivery()
    let root = TemporaryCatalog()
    // This transport deliberately ignores cancellation. An old response
    // must not claim the new request for the same path and byte range.
    actor Replies {
        var queued = [CheckedContinuation<Bool, Never>]()
        func valid() async -> Bool {
            await withCheckedContinuation { queued.append($0) }
        }
        func send() {
            for (index, reply) in queued.enumerated() { reply.resume(returning: index == 1) }
            queued.removeAll()
        }
    }
    let replies = Replies()
    let network = CatalogTransport(site: false) { path, _, _, _ in
        if path.contains("/search/details/"), !(await replies.valid()) { return Data() }
        let relative = path.split(separator: "/").dropFirst(2).joined(separator: "/")
        return try Data(contentsOf: source.appending(path: relative))
    }
    let db = try Catalog(directory: root.url, manifest: host.manifest, transport: network)
    let first = Task { try await db.paper(id: "acl-2023-short.133") }
    try #require(await eventually { await replies.queued.count == 1 })
    first.cancel()
    guard await eventually({ await db.readers == 0 }) else {
        await replies.send()
        Issue.record("Cancellation waited for a network response")
        return
    }
    await #expect(throws: CancellationError.self) { _ = try await first.value }
    let retry = Task { try await db.paper(id: "acl-2023-short.133") }
    let started = await eventually { await replies.queued.count == 2 }
    await replies.send()
    try #require(started)
    #expect(try await retry.value.id == "acl-2023-short.133")
    #expect(await db.waiting.downloads == 0)
}

@Test func switchingVersionsWaitsForTheOriginalPaperAndSupportsPausingAtCommit() async throws {
    let host = try Delivery()
    let root = TemporaryCatalog()
    let input = try #require(String(data: host.manifest.data, encoding: .utf8))
    let prior = try CatalogManifest(Data(input.replacingOccurrences(of: host.manifest.info.release,
                                                                    with: "before-handoff").utf8))
    let (started, announce) = AsyncStream<Void>.makeStream()
    let (gate, resume) = AsyncStream<Void>.makeStream()
    defer { resume.finish() }
    let network = CatalogTransport(site: false) { path, _, _, _ in
        if path == "catalog.json" {
            return try Data(contentsOf: source.deletingLastPathComponent().appending(path: "pin.json"))
        }
        if path.contains("/search/details/") {
            announce.yield()
            announce.finish()
            for await _ in gate { break }
        }
        let relative = path.split(separator: "/").dropFirst(2).joined(separator: "/")
        return try Data(contentsOf: source.appending(path: relative))
    }
    let db = try Catalog(directory: root.url, manifest: prior, transport: network)
    let plan = try await db.plan(.latest)
    let reading = Task {
        defer { announce.finish() }
        return try await db.paper(id: "acl-2023-short.133")
    }
    for await _ in started { break }

    // Two readers of one block. Cancelling one must not wait for the
    // other reader's network response, nor abort its shared request.
    let peer = Task { try await db.paper(id: "acl-2023-short.133") }
    try #require(await eventually { await db.waiting.downloads == 2 })
    peer.cancel()
    #expect(await eventually { await db.readers == 1 })

    func startUpdate() async throws -> Task<Catalog, Error> {
        let update = Task { try await db.install(plan, editions: []) }
        try #require(await eventually { await db.waiting.handoff == 0 })
        return update
    }
    let paused = try await startUpdate()
    paused.cancel()
    await #expect(throws: CancellationError.self) { _ = try await paused.value }
    #expect(try host.open(in: root.url, seed: prior).info.snapshot == prior.info.snapshot)
    let update = try await startUpdate()
    // A new read queued behind activation has not acquired the old
    // version. Dismissing it should release its continuation immediately.
    let queued = Task { try await db.search(Query()) }
    try #require(await eventually { await db.waiting.handoff == 1 })
    queued.cancel()
    #expect(await eventually { await db.waiting.handoff == 0 })
    resume.finish()
    await #expect(throws: CancellationError.self) { _ = try await peer.value }
    await #expect(throws: CancellationError.self) { _ = try await queued.value }
    let paper = try await reading.value
    let current = try await update.value
    #expect(paper.id == "acl-2023-short.133")
    #expect(current.info.snapshot == host.manifest.info.snapshot)
    await #expect(throws: CatalogDeliveryError.outdated) { _ = try await db.search(Query()) }
}
