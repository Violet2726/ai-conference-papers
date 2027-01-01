import Foundation

/// Exercise the actual website's static server and URLSession. A cold search
/// must request byte ranges, while an installation can fetch whole packs.
private actor Traffic {
    var whole = 0, partial = 0
    var received = 0

    func record(_ path: String, _ data: Data, _ range: Range<Int>?) throws {
        if let range {
            guard data.count == range.count else { throw CatalogError.integrity }
            partial += 1
        } else if path.hasSuffix(".bin") {
            whole += 1
        }
        received += data.count
    }
}

extension Exchange {
    static func testPublication(_ directory: URL, site: String) async throws {
        guard let origin = URL(string: site), let host = origin.host, !host.isEmpty,
              origin.user == nil, origin.password == nil, origin.query == nil, origin.fragment == nil,
              origin.path.isEmpty || origin.path == "/",
              origin.scheme == "https" || (origin.scheme == "http" && host == "127.0.0.1")
        else { throw CatalogError.integrity }
        let source = URL(fileURLWithPath: "../paperdata/release/manifest.json")
        let manifest = try CatalogManifest(Data(contentsOf: source))
        let root = directory.appending(path: "Catalog")
        let traffic = Traffic()
        let http = CatalogTransport.website(origin)
        let resource = "snapshots/" + manifest.info.snapshot + "/manifest.json"
        let published = try await http.read(resource, 2 << 20, false)
        guard try published == Data(contentsOf: source) else { throw CatalogError.integrity }
        let measured = CatalogTransport(site: true) { path, limit, cellular, range in
            let body = try await http.send(path, limit, cellular, range)
            try await traffic.record(path, body, range)
            return body
        }
        let q = Query("C++")
        let online: SearchPage, next: SearchPage
        do {
            let cold = try Catalog(directory: root, manifest: manifest, transport: measured)
            online = try await cold.search(q, limit: SearchPage.firstBatch, explaining: true)
            guard online.total > 0, !online.items.isEmpty, !online.evidence.isEmpty,
                  await traffic.partial > 0, await traffic.whole == 0 else { throw CatalogError.integrity }
            print("Cold search read \(await traffic.received) bytes, including \(await traffic.partial) ranges.")
            next = try await cold.search(online.query, offset: online.items.count,
                                         limit: SearchPage.nextBatch, explaining: true)
        }
        // Immutable cache entries must not select a catalog. Only the installed
        // app's seed or a committed receipt can do that.
        let seed = try CatalogManifest(Data(contentsOf: URL(fileURLWithPath: "App/CatalogSeed.json")))
        let catalog = try Catalog(directory: root, manifest: seed, transport: measured)
        let plan = try await catalog.plan(.latest)
        guard catalog.info.snapshot == seed.info.snapshot, plan.info.snapshot == manifest.info.snapshot,
              plan.changesVersion == (seed.info.snapshot != manifest.info.snapshot) else { throw CatalogError.integrity }
        print("Installing \(plan.info.release) from the \(seed.info.release) app seed.")
        let all = Set(plan.info.editions.map(\.key))
        let estimate = plan.estimate(all)
        let before = await traffic.received
        let installed = try await catalog.install(plan, editions: all)
        let transferred = await traffic.received - before
        let state = try await installed.storage()
        guard !state.needsRepair, state.editions == all, state.offlineBytes == estimate.bytes,
              transferred == estimate.download, await traffic.whole > 0 else { throw CatalogError.integrity }
        print("Verified \(state.offlineBytes) bytes across \(all.count) editions. Read \(transferred) additional bytes.")
        // Reopen the installed selection with all network access disabled.
        let offline = CatalogTransport(site: false) { _, _, _, _ in throw CatalogDeliveryError.offline }
        let fresh = try Catalog(directory: root, manifest: seed, transport: offline)
        guard fresh.info.snapshot == manifest.info.snapshot else { throw CatalogError.integrity }
        try await fresh.verify()
        let repeated = try await fresh.search(q, explaining: true)
        guard online.total == repeated.total, online.items + next.items == repeated.items,
              online.evidence.merging(next.evidence, uniquingKeysWith: { a, _ in a }) == repeated.evidence
        else { throw CatalogError.integrity }
        let other = try await fresh.search(Query(#""graph neural networks""#), explaining: true)
        guard other.total > 0, !other.evidence.isEmpty else { throw CatalogError.integrity }
        var selected = Query("retrieval")
        selected.editions = ["acl/2023"]
        let reference = try await fresh.search(selected, explaining: true)
        let partial = try await fresh.plan()
        let smaller = try await fresh.install(partial, editions: Set(selected.editions))
        let result = try await smaller.search(selected, explaining: true)
        guard result.items == reference.items, result.total == reference.total, result.scope == reference.scope,
              result.scope < fresh.info.records, result.total > 0 else { throw CatalogError.integrity }
        print("Verified full and partial offline queries after relaunch. \(await traffic.whole) packs and \(await traffic.partial) ranges.")
    }
}
