import SwiftUI
import UniformTypeIdentifiers
import PapersCore

struct BackupView: View {
    @Environment(Workspace.self) private var workspace
    @State private var working = false
    @State private var importing = false
    @State private var files: StagedExport?
    @State private var preview: [LibraryValue]?
    @State private var message: String?
    @State private var problem: String?

    var body: some View {
        Form {
            Section {
                LabeledContent("当前书库", value: workspace.account?.email ?? "仅此 iPhone")
                LabeledContent("论文记录", value: workspace.data.entries.count.formatted())
                LabeledContent("检索记录", value: workspace.data.queries.count.formatted())
                LabeledContent("摘要译文", value: workspace.data.translations.count.formatted())
            } footer: {
                Text("包含收藏、个人标签、笔记、摘录、阅读进度及历史。不含账号凭据、密钥或云端任务。")
            }
            Section {
                Button("导出书库备份", systemImage: "square.and.arrow.up") { prepare() }
                    .disabled(!workspace.data.conflicts.isEmpty)
                Button("恢复书库备份", systemImage: "square.and.arrow.down") { importing = true }
                    .disabled(workspace.account != nil && workspace.lastSync == nil)
            } footer: {
                if !workspace.data.conflicts.isEmpty { Text("请先在账号页核对有冲突的修改。") }
                else if workspace.account != nil && workspace.lastSync == nil { Text("请先完成本次登录的首次同步，再恢复备份。") }
                else { Text("与网页版共用 JSON 格式。大书库会分卷，请逐个文件恢复。备份可直接阅读，请保存在可信位置。") }
            }
            if !workspace.documents.isEmpty {
                Section {
                    Button("另存全部 PDF", systemImage: "doc.on.doc") {
                        let urls = Set(workspace.documents.map { workspace.pdfs.url($0) })
                        files = StagedExport(urls: Array(urls), staging: nil)
                    }
                } footer: {
                    Text("PDF 不包含在书库备份中。文件以内容摘要命名，同一文件只导出一次。可在「离线 PDF」中重新导入。")
                }
            }
            if let message { Text(message) }
            if let problem { Text(problem).foregroundStyle(.red) }
        }
        .disabled(working)
        .overlay { if working { ProgressView("正在处理书库").padding().background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14)) } }
        .navigationTitle("备份与恢复").navigationBarTitleDisplayMode(.inline)
        .interactiveDismissDisabled(working)
        .sheet(item: $files) { export in
            SaveCopies(urls: export.urls) { completed in
                if completed { message = "已导出 \(export.urls.count) 个文件" }
                files = nil
            }
            .onDisappear { export.clear() }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.json]) { result in
            run {
                let url = try result.get()
                preview = try await Task.detached(priority: .userInitiated) { try Self.read(url) }.value
            }
        }
        .confirmationDialog("恢复到「\(workspace.account?.email ?? "仅此 iPhone")」？", isPresented: Binding(
            get: { preview != nil }, set: { if !$0 { preview = nil } }), titleVisibility: .visible, presenting: preview
        ) { records in
            Button("导入缺少的记录") {
                run {
                    let count = try await workspace.store.importMissing(records)
                    try await workspace.changed()
                    message = "已导入 \(count) 项，跳过 \(records.count - count) 项。"
                }
            }
        } message: { records in
            Text("共 \(records.count) 项。已有的记录和云端删除标记会保留。" + (workspace.online ? "导入后会同步到当前账号。" : ""))
        }
    }

    private func run(_ work: @escaping @MainActor () async throws -> Void) {
        guard !working else { return }
        working = true
        problem = nil
        message = nil
        Task {
            defer { working = false }
            do { try await work() }
            catch { problem = error is DecodingError ? "无法识别此备份，请选择完整的书库 JSON 文件。" : error.localizedDescription }
        }
    }

    nonisolated static func removeInterruptedExports() {
        try? FileManager.default.removeItem(at: StagedExport.parent)
    }

    private func prepare() {
        run {
            let snapshot = try await workspace.store.snapshot()
            files = try await Task.detached(priority: .userInitiated) {
                try StagedExport.archive(snapshot)
            }.value
        }
    }

    nonisolated private static func read(_ url: URL) throws -> [LibraryValue] {
        guard url.isFileURL else { throw LibraryError.invalid }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        var bytes = Data()
        while let part = try handle.read(upToCount: 1 << 20), !part.isEmpty {
            guard bytes.count + part.count <= LibraryBackup.byteLimit else { throw LibraryError.invalid }
            bytes.append(part)
        }
        return try LibraryBackup.read(bytes)
    }
}

private struct StagedExport: Identifiable, Sendable {
    let id = UUID()
    let urls: [URL]
    let staging: URL?

    static var parent: URL { URL.temporaryDirectory.appending(path: "PapersBackups", directoryHint: .isDirectory) }

    static func archive(_ snapshot: LibrarySnapshot) throws -> Self {
        let folder = parent.appending(path: UUID().uuidString, directoryHint: .isDirectory)
        let fm = FileManager.default
        try fm.createDirectory(at: folder, withIntermediateDirectories: true,
                               attributes: [.protectionKey: FileProtectionType.complete])
        do {
            var items = [URL]()
            let stamp = String(Date().ISO8601Format().prefix(10))
            try LibraryBackup.export(snapshot) { bytes in
                let file = folder.appending(path: "Papers-\(stamp)-\(items.count + 1).json")
                try bytes.write(to: file, options: [.atomic, .completeFileProtection])
                items.append(file)
            }
            return StagedExport(urls: items, staging: folder)
        } catch {
            try? fm.removeItem(at: folder)
            throw error
        }
    }
    func clear() {
        if let staging { try? FileManager.default.removeItem(at: staging) }
    }
}

private struct SaveCopies: UIViewControllerRepresentable {
    let urls: [URL]
    let finish: (Bool) -> Void

    final class Coordinator: NSObject, UIDocumentPickerDelegate {
        let finish: (Bool) -> Void
        init(_ finish: @escaping (Bool) -> Void) { self.finish = finish }
        func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) {
            finish(!urls.isEmpty)
        }
        func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) { finish(false) }
    }
    func makeCoordinator() -> Coordinator { Coordinator(finish) }
    func makeUIViewController(context: Context) -> UIDocumentPickerViewController {
        let picker = UIDocumentPickerViewController(forExporting: urls, asCopy: true)
        picker.delegate = context.coordinator
        return picker
    }
    func updateUIViewController(_ controller: UIDocumentPickerViewController, context: Context) {}
}
