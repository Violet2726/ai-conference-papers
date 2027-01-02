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
    enum Progress {
        case preparing
        case downloading(done: Int, total: Int)
        case verifying
    }
    private(set) var progress: Progress?
    private(set) var message: String?
    private(set) var problem: String?
    var cellular: Bool {
        didSet { UserDefaults.standard.set(cellular, forKey: "catalog.cellular") }
    }
    @ObservationIgnored private var transfer: Task<Void, Never>?

    init(_ catalog: Catalog) async {
        self.catalog = catalog
        self.editions = await catalog.savedEditions()
        cellular = UserDefaults.standard.bool(forKey: "catalog.cellular")
    }

    var label: String {
        switch progress {
        case .preparing: return "正在检查本机数据"
        case .downloading: return "正在下载"
        case .verifying: return "正在校验"
        case nil: break
        }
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

    private func perform(installing: Bool = false, _ action: @escaping @MainActor () async throws -> String) {
        guard !busy else { return }
        busy = true
        if installing { progress = .preparing }
        message = nil
        problem = nil
        transfer = Task {
            var cancelled = false
            do { message = try await action() }
            catch {
                cancelled = error is CancellationError || Task.isCancelled
                if !cancelled { problem = error.localizedDescription }
            }
            progress = nil
            await reload()
            if cancelled {
                message = status?.interrupted == nil ? "操作已取消。" : "已暂停，可继续下载。"
            }
            busy = false
            transfer = nil
        }
    }

    func start(_ plan: CatalogPlan, selected: Set<String>) {
        perform(installing: true) { [self] in try await apply(plan, selected) }
    }

    private func apply(_ plan: CatalogPlan, _ selected: Set<String>) async throws -> String {
        let updated = try await catalog.install(plan, editions: selected, cellular: cellular) { @MainActor [self] done, total in
            progress = done == total ? .verifying : .downloading(done: done, total: total)
        }
        catalog = updated
        editions = selected
        return plan.changesVersion ? "已切换到 \(updated.info.release)。" : "离线范围已更新。"
    }

    func pause() { transfer?.cancel() }

    func resume() {
        guard let selected = status?.interrupted else { return }
        perform(installing: true) { [self] in
            let plan = try await catalog.plan(.interrupted, cellular: cellular)
            return try await apply(plan, selected)
        }
    }

    func repair() {
        guard !editions.isEmpty, status?.interrupted == nil else { return }
        perform(installing: true) { [self] in
            let selection = editions
            let plan = try await catalog.plan(.current, cellular: cellular)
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
