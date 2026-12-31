import SwiftUI
import PapersCore

@MainActor
enum Installation {
    static var localOpenTime: Duration?

    static var version: String {
        let info = Bundle.main.infoDictionary
        return (info?["CFBundleShortVersionString"] as? String ?? "") + " (" + (info?["CFBundleVersion"] as? String ?? "") + ")"
    }

    static func recordLaunch() {
        let defaults = UserDefaults.standard
        let previous = defaults.string(forKey: "install.current")
        guard previous != version else { return }
        defaults.set(previous, forKey: "install.previous")
        defaults.set(version, forKey: "install.current")
    }
}

struct LocalCheck: View {
    @Environment(Workspace.self) private var workspace
    @State private var checking = false
    @State private var stage = ""
    @State private var complete = 0
    @State private var count = 0
    @State private var saved: Int?
    @State private var notes: Int?
    @State private var verifiedCatalog = false
    @State private var verifiedLibrary = false
    @State private var finished: Date?
    @State private var inventory: LibraryCheck?
    @State private var errors = [String]()
    @State private var timing: CatalogTiming?
    @State private var measuring = false
    @State private var measurementError: String?
    @Environment(\.scenePhase) private var phase

    private var device: String {
        #if targetEnvironment(simulator)
        "iPhone 模拟器"
        #else
        UIDevice.current.model
        #endif
    }

    var body: some View {
        List {
            Section {
                LabeledContent("设备", value: device)
                LabeledContent("iOS", value: UIDevice.current.systemVersion)
                LabeledContent("当前版本", value: Installation.version)
                if let previous = UserDefaults.standard.string(forKey: "install.previous") {
                    LabeledContent("此安装的上一版本", value: previous)
                }
                LabeledContent("应用标识") {
                    Text(Bundle.main.bundleIdentifier ?? "").font(.footnote.monospaced()).textSelection(.enabled)
                }
            } header: {
                Text("安装信息")
            } footer: {
                Text("覆盖安装时请使用相同的签名账号和应用标识。签名有效期请在安装工具中核对。")
            }

            Section {
                LabeledContent("论文数", value: workspace.catalog.info.records.formatted())
                LabeledContent("发布版本", value: workspace.catalog.info.release)
                Text(verbatim: workspace.pin).font(.caption.monospaced()).textSelection(.enabled)
                    .foregroundStyle(.secondary)
            } header: { Text("论文目录") }

            Section {
                if checking {
                    ProgressView(stage, value: Double(complete), total: Double(max(1, count)))
                    Button("停止检查", role: .cancel) { checking = false }
                } else {
                    Button("检查本机数据", systemImage: "checkmark.shield") { checking = true }
                        .accessibilityIdentifier("checkLocal").disabled(measuring)
                }
                if verifiedCatalog { Label("目录与已下载分块校验通过", systemImage: "checkmark.circle") }
                if verifiedLibrary, let saved, let notes {
                    Label("书库结构与记录检查通过", systemImage: "checkmark.circle")
                    LabeledContent("已收藏", value: saved.formatted())
                    LabeledContent("带有笔记的论文", value: notes.formatted())
                }
                if let finished {
                    if errors.isEmpty {
                        Label("检查完成 · \(max(0, count - 2)) 份独立 PDF", systemImage: "checkmark.circle.fill")
                            .foregroundStyle(.green).accessibilityIdentifier("checkPassed")
                    } else {
                        Label("有 \(errors.count) 项未通过检查", systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.orange)
                        ForEach(Array(errors.prefix(5).enumerated()), id: \.offset) { _, text in
                            Text(verbatim: text).font(.callout)
                        }
                    }
                    Text(finished.formatted()).font(.footnote).foregroundStyle(.secondary)
                }
            } footer: {
                Text("检查目录、当前书库以及每份 PDF 的 SHA-256 和页数。仅在本机读取，文件较多时会需要一些时间。")
            }
            LibraryComparison(current: inventory)
            Section {
                if let duration = Installation.localOpenTime {
                    LabeledContent("打开本机资料库", value: milliseconds(duration))
                }
                if measuring {
                    ProgressView("正在测量本机检索")
                    Button("取消测量", role: .cancel) { measuring = false }
                } else if workspace.downloads.editions.count == workspace.catalog.info.editions.count {
                    Button("测量离线检索", systemImage: "stopwatch") { measuring = true }
                        .disabled(checking).accessibilityIdentifier("measureCatalog")
                } else {
                    NavigationLink("下载完整目录后可测量离线检索") { CatalogDataView() }
                }
                if let message = measurementError { Text(message).foregroundStyle(.red) }
                if let timing {
                    LabeledContent("清除索引缓存后首查", value: milliseconds(timing.firstSearch))
                        .accessibilityIdentifier("firstMeasurement")
                    ForEach(timing.samples) { sample in
                        LabeledContent {
                            Text(milliseconds(sample.median)).monospacedDigit()
                                .accessibilityIdentifier("median-" + sample.id)
                        } label: {
                            VStack(alignment: .leading) {
                                Text(verbatim: sample.id).font(.callout)
                                Text("\(sample.total.formatted()) 篇").font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                    ShareLink(item: report(timing)) {
                        Label("分享性能测量", systemImage: "square.and.arrow.up")
                    }
                    .accessibilityIdentifier("shareMeasurements")
                }
            } header: {
                Text("本机性能")
            } footer: {
                Text("打开耗时包括目录、会话和书库初始化，不含系统启动或界面绘制。测量时清空应用内索引缓存，轮流检索 6 个查询。显示首次耗时和预热后 3 轮各自的中位数，包含前 \(SearchPage.firstBatch) 篇书目及命中依据。不会写入历史。分享内容仅含系统与应用版本、目录信息和固定测量结果。")
            }
        }
        .onChange(of: phase) { _, state in if state != .active { measuring = false } }
        .task(id: measuring) {
            guard measuring else { return }
            timing = nil
            measurementError = nil
            defer { if !Task.isCancelled { measuring = false } }
            do {
                let value = try await CatalogTiming.measure(workspace.catalog)
                if !Task.isCancelled { timing = value }
            } catch { if !Task.isCancelled { measurementError = error.localizedDescription } }
        }
        .navigationTitle("安装与离线检查").navigationBarTitleDisplayMode(.inline)
        .task(id: checking) { if checking { await verify() } }
    }

    private func report(_ timing: CatalogTiming) -> String {
        var lines = ["AI Conference Papers · " + Installation.version,
                     device + " · iOS " + UIDevice.current.systemVersion,
                     workspace.catalog.info.release + " · " + workspace.catalog.info.records.formatted() + " 篇",
                     workspace.pin]
        if let opened = Installation.localOpenTime {
            lines.append("本机资料初始化 " + milliseconds(opened))
        }
        lines.append("清除应用内索引缓存后，首次检索 retrieval 用时 " + milliseconds(timing.firstSearch))
        lines.append("固定检索前 \(SearchPage.firstBatch) 篇书目和命中依据 · 预热后 3 轮中位数")
        for sample in timing.samples {
            lines.append([sample.id, sample.total.formatted() + " 篇", milliseconds(sample.median)].joined(separator: " · "))
        }
        return lines.joined(separator: "\n")
    }

    private func milliseconds(_ value: Duration) -> String {
        let (seconds, attoseconds) = value.components
        let duration = Double(seconds) * 1_000 + Double(attoseconds) / 1e15
        return duration.formatted(.number.precision(.fractionLength(1))) + " ms"
    }

    private func verify() async {
        finished = nil
        inventory = nil
        var library: LibrarySnapshot?
        verifiedCatalog = false
        verifiedLibrary = false
        errors = []
        complete = 0
        count = 2
        defer { if !Task.isCancelled { checking = false } }
        stage = "检查论文目录"
        do { try await workspace.catalog.verify(); verifiedCatalog = true }
        catch { errors.append("目录 · " + error.localizedDescription) }
        guard !Task.isCancelled else { return }
        complete += 1
        stage = "检查书库"
        do {
            let data = try await workspace.store.verify()
            library = data
            saved = data.entries.values.filter { $0.saved > 0 }.count
            notes = data.entries.values.filter { !$0.note.isEmpty }.count
            verifiedLibrary = true
        } catch { errors.append("书库 · " + error.localizedDescription) }
        guard !Task.isCancelled else { return }
        complete += 1
        do {
            var seen = Set<String>()
            let index = try await workspace.pdfs.list()
            let files = index.filter { seen.insert($0.digest).inserted }
            count += files.count
            for (i, file) in files.enumerated() {
                guard !Task.isCancelled else { return }
                stage = "核对 PDF  \(i + 1) / \(files.count)"
                do { try await workspace.pdfs.verify(file) }
                catch { errors.append(file.origin.title + " · " + error.localizedDescription) }
                complete += 1
            }
            if let library, errors.isEmpty {
                stage = "汇总核对结果"
                let latest = try await LibraryCheck.make(version: Installation.version, library: library, files: index)
                guard !Task.isCancelled else { return }
                inventory = latest
            }
        } catch { errors.append("PDF 索引 · " + error.localizedDescription) }
        guard !Task.isCancelled else { return }
        finished = Date()
    }
}
