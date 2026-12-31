import SwiftUI
import PapersCore

enum Installation {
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
    @State private var errors = [String]()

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
            } header: { Text("离线目录") }

            Section {
                if checking {
                    ProgressView(stage, value: Double(complete), total: Double(max(1, count)))
                    Button("停止检查", role: .cancel) { checking = false }
                } else {
                    Button("检查本机数据", systemImage: "checkmark.shield") { checking = true }
                        .accessibilityIdentifier("checkLocal")
                }
                if verifiedCatalog { Label("目录结构和标识抽查通过", systemImage: "checkmark.circle") }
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
        }
        .navigationTitle("安装与离线检查").navigationBarTitleDisplayMode(.inline)
        .task(id: checking) { if checking { await verify() } }
    }

    private func verify() async {
        finished = nil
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
            saved = data.entries.values.filter { $0.saved > 0 }.count
            notes = data.entries.values.filter { !$0.note.isEmpty }.count
            verifiedLibrary = true
        } catch { errors.append("书库 · " + error.localizedDescription) }
        guard !Task.isCancelled else { return }
        complete += 1
        do {
            var seen = Set<String>()
            let files = try await workspace.pdfs.list().filter { seen.insert($0.digest).inserted }
            count += files.count
            for (i, file) in files.enumerated() {
                guard !Task.isCancelled else { return }
                stage = "核对 PDF  \(i + 1) / \(files.count)"
                do { try await workspace.pdfs.verify(file) }
                catch { errors.append(file.origin.title + " · " + error.localizedDescription) }
                complete += 1
            }
        } catch { errors.append("PDF 索引 · " + error.localizedDescription) }
        guard !Task.isCancelled else { return }
        finished = Date()
    }
}
