import SwiftUI
import UniformTypeIdentifiers
import PapersCore

struct BackupView: View {
    @Environment(Workspace.self) private var workspace
    @State private var working = false
    @State private var checking: Task<Void, Never>?
    @State private var importing = false
    @State private var files: StagedExport?
    @State private var choosingPDF = false
    @State private var preview: Restoration?
    @State private var progress = "正在处理书库"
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
                Button("恢复书库备份", systemImage: "square.and.arrow.down") { choosingPDF = false; importing = true }
                    .disabled(workspace.account != nil && workspace.lastSync == nil)
            } footer: {
                if !workspace.data.conflicts.isEmpty { Text("请先在账号页核对有冲突的修改。") }
                else if workspace.account != nil && workspace.lastSync == nil { Text("请先完成本次登录的首次同步，再恢复备份。") }
                else { Text("与网页版共用 JSON 格式。大书库会分卷，请逐个文件恢复。备份可直接阅读，请保存在可信位置。") }
            }
            Section {
                Button("导出 PDF 与阅读索引", systemImage: "doc.on.doc") { exportPDFs() }
                    .disabled(workspace.documents.isEmpty)
                Button("从文件夹恢复 PDF", systemImage: "folder") { choosingPDF = true; importing = true }
            } footer: {
                Text("请导出到新的空文件夹。Papers-PDF.json 记录标题、论文关联、译本与位置。同一份 PDF 只导出一次。恢复时选择该文件夹，保留已有副本。")
            }
            if let message { Text(message) }
            if let problem { Text(problem).foregroundStyle(.red) }
        }
        .disabled(working)
        .overlay {
            if working {
                VStack(spacing: 14) {
                    ProgressView(progress)
                    if let checking { Button("取消") { checking.cancel() } }
                }.padding().background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
            }
        }
        .onDisappear { checking?.cancel() }
        .navigationTitle("备份与恢复").navigationBarTitleDisplayMode(.inline)
        .interactiveDismissDisabled(working)
        .sheet(item: $files) { export in
            SaveCopies(urls: export.urls) { completed in
                if completed { message = "已导出 \(export.urls.count) 个文件" }
                files = nil
            }
            .onDisappear { export.clear() }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: choosingPDF ? [.folder] : [.json]) { result in
            run {
                let url = try result.get()
                let folder = choosingPDF
                preview = try await Task.detached(priority: .userInitiated) { try Restoration.read(url, folder: folder) }.value
            }
        }
        .confirmationDialog("恢复到「\(workspace.account?.email ?? "仅此 iPhone")」？", isPresented: Binding(
            get: { preview != nil }, set: { if !$0 { preview = nil } }), titleVisibility: .visible, presenting: preview
        ) { restore in
            Button("导入缺少的资料") { run { try await apply(restore) } }
        } message: { restore in
            switch restore {
            case .records(let records):
                Text("共 \(records.count) 项。已有的记录和云端删除标记会保留。" + (workspace.online ? "导入后会同步到当前账号。" : ""))
            case .documents(_, let files):
                Text("共 \(files.count) 项。请只恢复自己导出的文件夹。将逐个核对文件摘要和页数，PDF 仅存入本机。")
            }
        }
    }

    private func apply(_ restore: Restoration) async throws {
        switch restore {
        case .records(let records):
            let count = try await workspace.store.importMissing(records)
            try await workspace.changed()
            message = "已导入 \(count) 项，跳过 \(records.count - count) 项。"
        case .documents(let folder, let records):
            let (imported, failed) = try await workspace.restorePDFs(records, from: folder) { n, count in
                progress = "核对 PDF  \(n) / \(count)"
            }
            message = "新增 \(imported) 项，已有 \(records.count - imported - failed.count) 项。"
            if !failed.isEmpty {
                problem = "有 \(failed.count) 项未能读取或核对。请检查文件、授权和可用空间后重新选择文件夹。\n" +
                    failed.prefix(3).joined(separator: "\n")
            }
        }
    }

    private func exportPDFs() {
        run(cancellable: true) {
            let (records, urls) = try await workspace.pdfs.exportFiles { n, count in
                progress = "核对 PDF  \(n) / \(count)"
            }
            try Task.checkCancellation()
            let export = try await Task.detached(priority: .userInitiated) {
                try StagedExport.documents(records, urls: urls)
            }.value
            if Task.isCancelled { export.clear() }
            else { files = export }
        }
    }

    private func run(cancellable: Bool = false, _ work: @escaping @MainActor () async throws -> Void) {
        guard !working else { return }
        working = true
        progress = "正在处理书库"
        problem = nil
        message = nil
        let task = Task {
            defer { working = false; checking = nil }
            do { try await work() }
            catch is CancellationError { return }
            catch { problem = error is DecodingError ? "无法识别此备份，请检查书库文件或 PDF 索引是否完整。" : error.localizedDescription }
        }
        if cancellable { checking = task }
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
}

private enum Restoration: Sendable {
    case records([LibraryValue])
    case documents(URL, [PDFFile])

    static func read(_ url: URL, folder: Bool) throws -> Self {
        let bytes = try ImportedFile.read(url, member: folder ? PDFBackup.filename : nil,
                                          limit: folder ? PDFBackup.byteLimit : LibraryBackup.byteLimit)
        if folder { return .documents(url, try PDFBackup.read(bytes)) }
        return .records(try LibraryBackup.read(bytes))
    }
}

enum ImportedFile {
    static func read(_ url: URL, member: String? = nil, limit: Int) throws -> Data {
        guard url.isFileURL else { throw CocoaError(.fileReadUnsupportedScheme) }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let input = member.map { url.appending(path: $0) } ?? url
        let metadata = try input.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
        guard metadata.isRegularFile == true, metadata.isSymbolicLink != true else { throw CocoaError(.fileReadCorruptFile) }
        let handle = try FileHandle(forReadingFrom: input)
        defer { try? handle.close() }
        var bytes = Data()
        while let part = try handle.read(upToCount: 1 << 20), !part.isEmpty {
            guard bytes.count + part.count <= limit else { throw CocoaError(.fileReadTooLarge) }
            bytes.append(part)
        }
        return bytes
    }
}

struct StagedExport: Identifiable, Sendable {
    let id = UUID()
    let urls: [URL]
    let staging: URL

    static var parent: URL { URL.temporaryDirectory.appending(path: "PapersBackups", directoryHint: .isDirectory) }

    static func documents(_ records: [PDFFile], urls: [URL]) throws -> Self {
        try create { folder in
            let index = folder.appending(path: PDFBackup.filename)
            try PDFBackup.export(records).write(to: index, options: [.atomic, .completeFileProtection])
            return [index] + urls
        }
    }

    static func single(_ bytes: Data, suffix: String) throws -> Self {
        try create { folder in
            let url = folder.appending(path: "Papers-" + String(Date().ISO8601Format().prefix(10)) + "." + suffix)
            try bytes.write(to: url, options: [.atomic, .completeFileProtection])
            return [url]
        }
    }

    static func archive(_ snapshot: LibrarySnapshot) throws -> Self {
        try create { folder in
            var items = [URL]()
            let stamp = String(Date().ISO8601Format().prefix(10))
            try LibraryBackup.export(snapshot) { bytes in
                let file = folder.appending(path: "Papers-\(stamp)-\(items.count + 1).json")
                try bytes.write(to: file, options: [.atomic, .completeFileProtection])
                items.append(file)
            }
            return items
        }
    }

    private static func create(_ write: (URL) throws -> [URL]) throws -> Self {
        let folder = parent.appending(path: UUID().uuidString, directoryHint: .isDirectory)
        let fm = FileManager.default
        try fm.createDirectory(at: folder, withIntermediateDirectories: true,
                               attributes: [.protectionKey: FileProtectionType.complete])
        do {
            return StagedExport(urls: try write(folder), staging: folder)
        } catch {
            try? fm.removeItem(at: folder)
            throw error
        }
    }
    func clear() {
        try? FileManager.default.removeItem(at: staging)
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
