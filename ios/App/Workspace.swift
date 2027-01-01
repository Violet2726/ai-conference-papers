import Foundation
import SwiftUI
import PapersCore

private extension LibraryStore {
    @concurrent
    static func open(_ directory: URL, owner: String? = nil) async throws -> LibraryStore {
        try LibraryStore(directory: directory, owner: owner)
    }
}

@MainActor @Observable
final class Workspace {
    let downloads: CatalogDownloads
    var catalog: Catalog { downloads.catalog }
    let cloud: Cloud
    let store: LibraryStore
    let pdfs: PDFLibrary
    let translations: TranslationCenter
    var presentAccount = false
    var documents = [PDFFile]()
    let directory: URL
    let id = UUID()
    var account: Account?
    var data = LibrarySnapshot()
    var issue: String?
    var syncMessage: String?
    var lastSync: Date?
    var syncing = false
    private(set) var syncRequiresReview = false
    var expired = false
    var tracking: Bool
    private var debounce: Task<Void, Never>?
    private var dirty = false
    private var active = true
    private var refreshNumber = 0
    private var clearedAt = 0

    init(downloads: CatalogDownloads, cloud: Cloud, account: Account?) async throws {
        self.downloads = downloads
        self.cloud = cloud
        self.account = account
        let started = ContinuousClock.now
        let root = URL.applicationSupportDirectory.appending(path: "Library", directoryHint: .isDirectory)
        let documents = PDFLibrary(root: root, owner: account?.id ?? "device")
        async let initialFiles = documents.list()
        directory = root
        pdfs = documents
        let library = try await LibraryStore.open(root, owner: account?.id)
        store = library
        syncRequiresReview = try await library.requiresSyncReview()
        translations = TranslationCenter(cloud: cloud, store: library)
        tracking = UserDefaults.standard.object(forKey: "history." + (account?.id ?? "device")) as? Bool ?? true
        // Publish one coherent first screen. A late empty library must not replace
        // saved flags or move a search result while it is being selected.
        data = try await library.snapshot()
        do { self.documents = try await initialFiles }
        catch { issue = error.localizedDescription }
        LocalTiming.report("Library open", since: started)
    }

    var pin: String { catalog.info.snapshot }
    var owner: String { account?.id ?? "device" }
    var online: Bool { account != nil && !expired }
    var now: Int { Int(Date().timeIntervalSince1970 * 1000) }
    var syncLabel: String {
        if account == nil { return "仅保存在此 iPhone" }
        if expired { return "请重新登录" }
        if syncing { return "正在同步" }
        if syncRequiresReview { return CloudError.service("SYNC_RESET").localizedDescription }
        if let syncMessage { return syncMessage }
        if data.pending > 0 { return "\(data.pending) 项待同步" }
        if let lastSync { return "已同步 " + lastSync.formatted(date: .omitted, time: .shortened) }
        return "等待同步"
    }

    func setHistory(_ value: Bool) {
        tracking = value
        UserDefaults.standard.set(value, forKey: "history." + owner)
    }

    func reload() async throws {
        refreshNumber += 1
        let ticket = refreshNumber
        let state = try await store.snapshot()
        if ticket == refreshNumber && active { data = state }
    }

    func refreshFiles() async throws {
        documents = try await pdfs.list()
    }

    func saveReading(_ file: PDFFile, viewport: ReadingViewport, stamp: Int, card: Paper?) async throws {
        guard tracking, active, stamp > clearedAt,
              try await pdfs.progress(file, viewport: viewport, at: stamp) else { return }
        try await refreshFiles()
        guard let card, tracking, stamp > clearedAt else { return }
        let copy = file.origin.task.map { PDFPosition.Copy(id: $0, kind: file.origin.kind.rawValue, point: viewport.point) }
        let next = PDFPosition(sha256: file.source, page: file.sourcePage(for: viewport.page), at: stamp,
                               first: file.origin.first, last: file.origin.last, copy: copy)
        try await edit(card) {
            $0.opened = max($0.opened, stamp)
            $0.pdfPosition = $0.pdfPosition?.merged(with: next) ?? next
        }
    }

    func handle(_ error: Error) {
        if error is CancellationError || !active { return }
        if let error = error as? CloudError, error.needsLogin { expired = true }
        issue = error.localizedDescription
    }

    func changed() async throws {
        try await reload()
        guard online, active, !syncRequiresReview || syncing else { return }
        dirty = true
        debounce?.cancel()
        debounce = Task { [weak self] in
            do { try await Task.sleep(for: .milliseconds(800)) } catch { return }
            await self?.sync()
        }
    }

    func stop() {
        active = false
        debounce?.cancel()
    }

    /// A single foreground loop follows the account even after the submission
    /// sheet or task closes. Idle checks do not issue a network request.
    func foreground() async {
        let clock = ContinuousClock()
        var nextSync = clock.now
        var nextPoll = clock.now
        while !Task.isCancelled && online && active {
            if clock.now >= nextSync {
                await sync()
                nextSync = clock.now.advanced(by: .seconds(45))
            }
            guard !Task.isCancelled, online, active else { return }
            let center = translations
            let busy = !center.current.isEmpty || !center.waiting.isEmpty
            if clock.now >= nextPoll || busy && center.alert == nil {
                await center.poll(self)
                nextPoll = clock.now.advanced(by: .seconds(center.alert == nil ? 45 : 20))
            }
            do { try await Task.sleep(for: .seconds(5)) } catch { return }
        }
    }

    func accept(_ current: Account) async throws {
        guard active, let prior = account, current.id == prior.id else { throw LibraryError.wrongAccount }
        guard current.preference_revision >= prior.preference_revision else { return }
        try await cloud.update(current)
        guard active, let latest = account, current.preference_revision >= latest.preference_revision else { return }
        self.account = current
    }

    func sync(reviewed: Bool = false) async {
        guard active, online, !syncing, let account, reviewed || !syncRequiresReview else { return }
        syncing = true
        defer { syncing = false }
        do {
            let current: Account = try await cloud.request(.account, "session")
            try await accept(current)
            while active {
                dirty = false
                let sent = try await store.batch()
                let result: SyncResult = try await cloud.post(.account, "library", sent)
                guard active else { return }
                try await store.apply(result, sent: sent, owner: account.id)
                guard result.more || !sent.edits.isEmpty || dirty else { break }
                try Task.checkCancellation()
            }
            try await reload()
            syncMessage = nil
            if syncRequiresReview {
                try await store.setSyncReview(false)
                syncRequiresReview = false
            }
            lastSync = Date()
        } catch {
            if error is CancellationError || !active { return }
            if let service = error as? CloudError {
                if service.needsLogin { expired = true }
                if case .service("SYNC_RESET") = service {
                    syncRequiresReview = true
                    do { try await store.setSyncReview(true) }
                    catch { issue = error.localizedDescription }
                }
            }
            syncMessage = error is URLError ? "离线 · 已保留本机修改" : error.localizedDescription
            try? await reload()
        }
    }

    @discardableResult
    func edit(_ card: Paper, _ block: @Sendable (inout LibraryEntry) throws -> Void) async throws -> LibraryEntry {
        guard active else { throw LibraryError.wrongAccount }
        var metadata = card
        var revision = pin
        if let prior = data.entries[card.id], prior.snapshot != pin {
            // A row may have arrived from a newer Web catalog. Never relabel
            // an old card or a removed paper as part of the current snapshot.
            do { metadata = try await catalog.paper(id: card.id) }
            catch CatalogError.missing { metadata = prior.card; revision = prior.snapshot }
        }
        guard active else { throw LibraryError.wrongAccount }
        let updated = try await store.change(card: metadata, snapshot: revision, block)
        try await changed()
        return updated
    }

    @discardableResult
    func remember(_ query: Query, pinned: Bool? = nil) async throws -> String? {
        guard pinned != nil || tracking, query != Query() else { return nil }
        let id = fingerprint(try query.identityBytes(snapshot: pin))
        if pinned == nil && data.queries.contains(where: { $0.id == id }) { return id }
        try await store.remember(query: query, id: id, snapshot: pin, at: now, pinned: pinned)
        try await changed()
        return id
    }

    func clearHistory() async throws {
        clearedAt = now
        try await store.clearHistory()
        try await pdfs.clearPositions()
        try await refreshFiles()
        try await changed()
    }

    func visit(_ card: Paper, from query: Query? = nil) async {
        guard tracking else { return }
        let stamp = now
        do {
            let searchID = try await remember(query ?? Query())
            let known = Set(data.queries.filter { $0.snapshot == pin }.map(\.id))
            guard tracking else { return }
            try await edit(card) {
                if $0.opened > stamp { return }
                $0.opened = stamp
                if let searchID { $0.searchId = searchID }
                else if let previous = $0.searchId, !known.contains(previous) { $0.searchId = nil }
            }
        } catch { handle(error) }
    }

    func bookmark(_ card: Paper) async {
        let stamp = now
        do { try await edit(card) { $0.saved = $0.saved > 0 ? 0 : stamp } }
        catch { handle(error) }
    }

    func markRead(_ card: Paper) async {
        do { try await edit(card) { $0.read.toggle() } }
        catch { handle(error) }
    }

    func setTag(_ tag: String, included: Bool, card: Paper) async throws {
        let stamp = now
        try await edit(card) { try $0.setTag(tag, included: included, at: stamp) }
    }

    func appendExcerpt(_ quote: String, page: Int?, to card: Paper, translated: Bool) async throws {
        let stamp = now
        let text = PDFExcerpt.passage(quote, page: page, translated: translated)
        try await edit(card) {
            $0.note += ($0.note.isEmpty ? "" : "\n\n") + text
            $0.version += 1
            $0.modified = stamp
        }
    }

    func saveNote(_ text: String, to card: Paper, replacing original: String, version: Int) async throws -> Int {
        let stamp = now
        return try await edit(card) {
            try $0.updateNote(text, replacing: original, version: version, at: stamp)
        }.version
    }

    func importDeviceOnly(includingPDFs: Bool, progress: (Int, Int) -> Void) async throws
        -> (records: Int, files: Int, failed: [String]) {
        guard online, active, lastSync != nil else { throw LibraryError.wrongAccount }
        let local = try await LibraryStore.open(directory)
        let snapshot = try await local.snapshot()
        let additions = snapshot.entries.values.map(LibraryValue.paper) + snapshot.queries.map(LibraryValue.query)
            + snapshot.translations.map(LibraryValue.translation)
        let records = try await store.importMissing(additions)
        try await changed()
        guard includingPDFs else { return (records, 0, []) }
        let source = PDFLibrary(root: directory, owner: "device")
        let items = try await source.list()
        let report = try await restorePDFs(items, from: source.directory, progress: progress)
        return (records, report.imported, report.failed)
    }

    func restorePDFs(_ records: [PDFFile], from folder: URL, progress: (Int, Int) -> Void) async throws
        -> (imported: Int, failed: [String]) {
        var imported = 0
        var failed = [String]()
        for (i, file) in records.enumerated() {
            try Task.checkCancellation()
            guard active else { throw LibraryError.wrongAccount }
            progress(i + 1, records.count)
            do {
                if try await pdfs.restore(file, from: folder) { imported += 1 }
            } catch { failed.append(file.origin.title) }
        }
        try await refreshFiles()
        return (imported, failed)
    }
}
