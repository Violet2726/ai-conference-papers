import SwiftUI
import PapersCore

/// One public download for the whole app. Changing account, dismissing the
/// picker or opening a paper never owns the lifetime of a catalog transfer.
@MainActor @Observable
final class CatalogDownloads {
    private(set) var catalog: Catalog
    private(set) var editions: Set<String>
    private(set) var status: CatalogStorage?
    private(set) var busy = false
    private(set) var progress: (done: Int, total: Int)?
    private(set) var message: String?
    private(set) var problem: String?
    var cellular: Bool {
        didSet { UserDefaults.standard.set(cellular, forKey: "catalog.cellular") }
    }
    @ObservationIgnored private var transfer: Task<Void, Never>?
    @ObservationIgnored private var operation = UUID()

    init(_ catalog: Catalog) async {
        self.catalog = catalog
        self.editions = await catalog.savedEditions()
        cellular = UserDefaults.standard.bool(forKey: "catalog.cellular")
    }

    var label: String {
        if progress != nil { return "正在下载" }
        if status?.needsRepair == true { return "需要修复" }
        if status?.interrupted != nil { return "等待继续" }
        if editions.isEmpty { return "按需读取" }
        if editions.count == catalog.info.editions.count { return "全部已下载" }
        return "\(editions.count) 届已下载"
    }

    func reload() async {
        let previous = catalog
        do {
            let current = try await previous.storage()
            if previous === catalog {
                status = current
                editions = current.editions
            }
        } catch {
            if previous === catalog, !Task.isCancelled { problem = error.localizedDescription }
        }
    }

    private func perform(_ action: @escaping @MainActor () async throws -> String) {
        guard !busy else { return }
        busy = true
        message = nil
        problem = nil
        let id = UUID()
        operation = id
        transfer = Task {
            do { message = try await action() }
            catch is CancellationError { message = "已暂停，校验通过的内容可继续使用。" }
            catch { if !Task.isCancelled { problem = error.localizedDescription } }
            self.operation = UUID()
            progress = nil
            await reload()
            busy = false
            transfer = nil
        }
    }

    func start(_ plan: CatalogPlan, selected: Set<String>) {
        guard !busy else { return }
        progress = (0, plan.estimate(selected).bytes)
        perform { [self] in try await apply(plan, selected) }
    }

    private func apply(_ plan: CatalogPlan, _ selected: Set<String>) async throws -> String {
        let id = operation
        let allowsCellular = cellular
        let updated = try await catalog.install(plan, editions: selected, cellular: allowsCellular) { [weak self] done, total in
            Task { @MainActor in
                guard let self, self.operation == id, done >= (self.progress?.done ?? 0) else { return }
                self.progress = (done, total)
            }
        }
        catalog = updated
        editions = selected
        return plan.changesVersion ? "已切换到 \(updated.info.release)。" : "离线范围已更新。"
    }

    func pause() { transfer?.cancel() }

    func resume() {
        guard !busy, let status, let selected = status.interrupted else { return }
        progress = (status.readyBytes, status.pendingBytes)
        perform { [self] in
            let plan = try await catalog.plan(.interrupted, cellular: cellular)
            return try await apply(plan, selected)
        }
    }

    func repair() {
        guard !editions.isEmpty, status?.interrupted == nil else { return }
        perform { [self] in
            let selection = editions
            let plan = try await catalog.plan(.current, cellular: cellular)
            progress = (0, plan.estimate(selection).bytes)
            _ = try await apply(plan, selection)
            return "已修复并核对离线数据。"
        }
    }

    func check() {
        perform { [self] in
            try await catalog.verify()
            return "已核对本机目录和离线分块。"
        }
    }

    enum Removal: String, Identifiable {
        case cache = "清理临时缓存"
        case interrupted = "放弃未完成的下载"
        case all = "移除本机论文目录和缓存"
        var id: Self { self }
    }

    func remove(_ item: Removal) {
        perform { [self] in
            switch item {
            case .cache: try await catalog.clearCache()
            case .interrupted: try await catalog.discardInterrupted()
            case .all: try await catalog.removeDownloads()
            }
            return "已完成清理。"
        }
    }
}
