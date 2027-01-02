import SwiftUI
import PapersCore

private func fileSize(_ bytes: Int) -> String {
    Int64(bytes).formatted(.byteCount(style: .file))
}

struct CatalogDataView: View {
    @Environment(Workspace.self) private var workspace
    @State private var removal: CatalogDownloads.Removal?
    private var data: CatalogDownloads { workspace.downloads }

    var body: some View {
        @Bindable var data = data
        let info = data.catalog.info
        Form {
            Section {
                LabeledContent("当前版本", value: info.release)
                LabeledContent("可检索", value: "\(info.editions.count) 届 · \(info.records.formatted()) 篇")
                if let local = data.status {
                    LabeledContent(data.progress == nil ? data.label : "已存离线数据", value: fileSize(local.offlineBytes))
                    if local.needsRepair {
                        Label(data.editions.isEmpty ? "下载记录不完整，请重新选择离线范围。" :
                              "部分离线文件缺失或损坏。已核验的文件会继续使用。", systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.orange)
                        if !data.editions.isEmpty && local.interrupted == nil {
                            Button("修复已下载数据", systemImage: "wrench.and.screwdriver") { data.repair() }
                                .disabled(data.busy)
                        }
                    }
                } else { ProgressView() }
            } footer: {
                Text("联网时可检索整个目录。下载后可在所选届次内离线查询并查看摘要。原文和译文在书库中单独管理。")
            }
            if let progress = data.progress {
                Section {
                    if case let .downloading(done, total) = progress {
                        ProgressView(value: Double(done), total: Double(total)) {
                            Text("正在下载论文数据")
                        } currentValueLabel: {
                            Text("\(fileSize(done)) / \(fileSize(total))").monospacedDigit()
                        }
                    } else {
                        ProgressView(data.label)
                    }
                    Button("暂停", systemImage: "pause") { data.pause() }
                }
            } else if let local = data.status, let interrupted = local.interrupted {
                Section {
                    LabeledContent("已保留 \(interrupted.count) 届的下载进度", value: fileSize(local.readyBytes))
                    Button("继续下载", systemImage: "play") { data.resume() }
                    Button(CatalogDownloads.Removal.interrupted.rawValue, role: .destructive) { removal = .interrupted }
                } header: { Text(local.pendingRelease ?? "未完成的下载") }
                .disabled(data.busy)
            } else if data.status != nil {
                Section {
                    NavigationLink { OfflinePicker(latest: false) } label: {
                        Label("选择离线内容", systemImage: "arrow.down.circle")
                    }.accessibilityIdentifier("chooseCatalog")
                    NavigationLink { OfflinePicker(latest: true) } label: {
                        Label("检查目录更新", systemImage: "arrow.triangle.2.circlepath")
                    }.accessibilityIdentifier("updateCatalog")
                    if !data.editions.isEmpty {
                        Button("核对已下载数据", systemImage: "checkmark.shield") { data.check() }
                    }
                }.disabled(data.busy)
            }
            if let problem = data.problem {
                Text(problem).foregroundStyle(.red)
            } else if let message = data.message {
                Text(message).font(.callout).foregroundStyle(.secondary)
                    .accessibilityIdentifier("catalogStatus")
            } else if data.busy && data.progress == nil { ProgressView("正在处理") }
            Section {
                Toggle("允许通过蜂窝网络下载", isOn: $data.cellular)
            } footer: {
                Text("仅影响离线目录及其更新。下载过程中请保持应用在前台。")
            }.disabled(data.busy)
            if let local = data.status {
                Section {
                    if local.available >= 0 { LabeledContent("本机可用", value: fileSize(local.available)) }
                    Button {
                        removal = .cache
                    } label: {
                        LabeledContent(CatalogDownloads.Removal.cache.rawValue, value: fileSize(local.cacheBytes))
                    }.disabled(local.cacheBytes == 0)
                    if local.needsRepair || local.offlineBytes > 0 || local.interrupted != nil {
                        Button(CatalogDownloads.Removal.all.rawValue, role: .destructive) { removal = .all }
                    }
                } header: { Text("储存空间") } footer: {
                    Text("临时缓存会自动清理。移除目录后仍会保留收藏、标签、笔记、阅读位置与已保存的文件。")
                }.disabled(data.busy)
            }
        }
        .navigationTitle("论文数据").navigationBarTitleDisplayMode(.inline)
        .task { await data.reload() }
        .confirmationDialog("确定清理？", isPresented: Binding(get: { removal != nil },
                            set: { if !$0 { removal = nil } }), titleVisibility: .visible, presenting: removal) { item in
            Button(item.rawValue, role: .destructive) { data.remove(item) }
        } message: { _ in
            Text("清理只影响这台 iPhone 上可重新下载的目录数据。")
        }
    }
}

private struct OfflinePicker: View {
    let latest: Bool
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    @State private var selected = Set<String>()
    @State private var year: Int?
    @State private var plan: CatalogPlan?
    @State private var failure: String?
    @State private var attempt = 0
    @State private var confirm = false

    private var data: CatalogDownloads { workspace.downloads }

    var body: some View {
        Group {
            if let plan {
                if latest && !plan.changesVersion {
                    ContentUnavailableView("已是最新目录", systemImage: "checkmark.circle",
                                           description: Text(plan.info.release))
                } else { picker(plan) }
            } else if let failure {
                ContentUnavailableView {
                    Label("无法读取目录", systemImage: "externaldrive.badge.exclamationmark")
                } description: {
                    Text(failure)
                } actions: {
                    Button("重试") { attempt += 1 }
                }
            } else { ProgressView("正在读取分块大小") }
        }
        .navigationTitle(latest ? "检查目录更新" : "选择离线内容")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: attempt) {
            failure = nil
            do {
                let next = try await data.catalog.plan(latest ? .latest : .current, cellular: data.cellular)
                try Task.checkCancellation()
                selected = data.editions.intersection(next.info.editions.map(\.key))
                plan = next
            } catch { if !Task.isCancelled { failure = error.localizedDescription } }
        }
    }

    private func picker(_ plan: CatalogPlan) -> some View {
        let editions = plan.info.editions
        let years = Set(editions.map(\.year)).sorted(by: >)
        let shown = year ?? years.first ?? 0
        let group = editions.filter { $0.year == shown }
        let estimate = plan.estimate(selected)
        let count = editions.filter { selected.contains($0.key) }.reduce(0) { $0 + $1.records }
        return List {
            Section {
                if latest { LabeledContent("新版本", value: plan.info.release) }
                LabeledContent("已选 \(selected.count) 届 · \(count.formatted()) 篇", value: fileSize(estimate.bytes))
                if estimate.download > 0 {
                    LabeledContent("需下载", value: fileSize(estimate.download))
                }
                Button(selected.count == editions.count ? "取消全选" : "选择全部届次") {
                    selected = selected.count == editions.count ? [] : Set(editions.map(\.key))
                }.accessibilityIdentifier("selectCatalog")
            } footer: {
                if estimate.shared > 0 {
                    Text("包含各届共用的 \(fileSize(estimate.shared)) 检索数据。所选范围内的相关性排序与联网时一致。")
                }
            }
            Section {
                Picker("年份", selection: Binding(get: { shown }, set: { year = $0 })) {
                    ForEach(years, id: \.self) { Text(String($0)).tag($0) }
                }.pickerStyle(.segmented)
                let keys = Set(group.map(\.key))
                Button(keys.isSubset(of: selected) ? "取消选择本年" : "选择本年全部会议") {
                    if keys.isSubset(of: selected) { selected.subtract(keys) }
                    else { selected.formUnion(keys) }
                }
                ForEach(group) { entry in
                    let chosen = selected.contains(entry.key)
                    Button {
                        if chosen { selected.remove(entry.key) }
                        else { selected.insert(entry.key) }
                    } label: {
                        HStack(spacing: 12) {
                            Image(systemName: chosen ? "checkmark.circle.fill" : "circle")
                                .foregroundStyle(chosen ? AnyShapeStyle(.tint) : AnyShapeStyle(.tertiary))
                                .imageScale(.large).accessibilityHidden(true)
                            Text(entry.venue).font(.headline).foregroundStyle(.primary)
                            Spacer()
                            Text("\(entry.records.formatted()) 篇").foregroundStyle(.secondary).monospacedDigit()
                        }.contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(chosen ? .isSelected : [])
                    .accessibilityIdentifier("download-" + entry.key)
                }
            }
        }
        .safeAreaBar(edge: .bottom) {
            Button {
                if !data.editions.isSubset(of: selected) { confirm = true }
                else { apply(plan) }
            } label: {
                Text(buttonTitle(plan, estimate)).frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent).controlSize(.large)
            .padding(.horizontal).padding(.vertical, 6)
            .disabled(data.busy || (selected.isEmpty && data.editions.isEmpty && !latest))
            .accessibilityIdentifier("applyCatalog")
        }
        .confirmationDialog("移除未选届次的离线数据？", isPresented: $confirm, titleVisibility: .visible) {
            Button("更新离线范围", role: .destructive) { apply(plan) }
        } message: {
            Text("新范围通过校验后再移除未选内容。书库、笔记和文件不受影响。")
        }
    }

    private func buttonTitle(_ plan: CatalogPlan, _ estimate: CatalogPlan.Estimate) -> String {
        if estimate.download > 0 { return "下载 " + fileSize(estimate.download) }
        if plan.changesVersion { return "更新目录" }
        if selected == data.editions { return "校验并修复" }
        return "应用离线范围"
    }

    private func apply(_ plan: CatalogPlan) {
        data.start(plan, selected: selected)
        dismiss()
    }
}
