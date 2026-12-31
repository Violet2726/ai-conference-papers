import SwiftUI
import UniformTypeIdentifiers
import PapersCore

struct PDFRow: View {
    let file: PDFFile
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(verbatim: file.origin.title).font(.headline).multilineTextAlignment(.leading)
            Text("\(file.origin.kind.label) · 第 \(file.page) / \(file.pages) 页 · " +
                 ByteCountFormatter.string(fromByteCount: Int64(file.bytes), countStyle: .file))
                .font(.subheadline).foregroundStyle(.secondary)
        }.foregroundStyle(.primary).padding(.vertical, 5)
    }
}

struct DownloadsView: View {
    @Environment(Workspace.self) private var workspace
    @State private var text = ""
    @State private var open: PDFFile?
    @State private var removing: PDFFile?
    @State private var draft: TranslationDraft?
    @State private var importing = false
    @State private var incoming: IncomingPDF?

    var body: some View {
        let rows = workspace.documents.filter { text.isEmpty || $0.origin.title.localizedStandardContains(text) }
            .sorted { ($0.visited, $0.added) > ($1.visited, $1.added) }
        List {
            if rows.isEmpty {
                if text.isEmpty {
                    ContentUnavailableView {
                        Label("还没有 PDF", systemImage: "doc.richtext")
                    } description: {
                        Text("打开论文原文会自动保存在这里，也可以从「文件」导入个人论文。")
                    } actions: {
                        Button("从文件导入") { importing = true }
                    }
                } else { ContentUnavailableView.search(text: text) }
            }
            ForEach(rows) { file in
                Button { open = file } label: { PDFRow(file: file) }
                    .accessibilityIdentifier("offline-" + (file.origin.paper ?? file.digest))
                    .swipeActions {
                        Button("移除", systemImage: "trash", role: .destructive) { removing = file }
                    }
                    .contextMenu {
                        if file.origin.paper == nil && file.origin.kind == .original {
                            Button("关联论文", systemImage: "link") {
                                incoming = IncomingPDF(url: workspace.pdfs.url(file), existing: file)
                            }
                        }
                        if workspace.online && file.origin.kind == .original {
                            Button("翻译 PDF", systemImage: "character.book.closed") { draft = TranslationDraft(local: file) }
                        }
                        ShareLink(item: workspace.pdfs.url(file)) { Label("分享 PDF", systemImage: "square.and.arrow.up") }
                        Button("移除本机副本", systemImage: "trash", role: .destructive) { removing = file }
                    }
            }
        }
        .listStyle(.plain)
        .navigationTitle("离线 PDF")
        .searchable(text: $text, prompt: "按标题查找")
        .toolbar {
            Button("导入 PDF", systemImage: "plus") { importing = true }
        }
        .modifier(PDFImportPresenter(incoming: $incoming))
        .task { do { try await workspace.refreshFiles() } catch { workspace.handle(error) } }
        .sheet(item: $draft) { PrepareTranslation(draft: $0) }
        .fullScreenCover(item: $open) { PDFReader(file: $0) }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.pdf]) { result in
            do { incoming = IncomingPDF(url: try result.get()) }
            catch { workspace.handle(error) }
        }
        .confirmationDialog("移除本机的 PDF？", isPresented: Binding(get: { removing != nil },
            set: { if !$0 { removing = nil } }), titleVisibility: .visible, presenting: removing) { file in
            Button("移除本机副本", role: .destructive) {
                Task {
                    do {
                        try await workspace.pdfs.remove(file)
                        try await workspace.refreshFiles()
                    } catch { workspace.handle(error) }
                }
            }
        } message: { _ in Text("移除后可能无法重新下载。已记录的笔记和云端原件会保留。") }
    }
}

struct PaperDocuments: View {
    let paper: Paper
    @Environment(Workspace.self) private var workspace
    @State private var open: PDFFile?
    @State private var transfer: Task<Void, Never>?
    @State private var incoming: IncomingPDF?
    @State private var importing = false
    @State private var failure: String?

    private var documents: [PDFFile] { workspace.documents.filter { $0.origin.paper == paper.id } }
    private var original: PDFFile? { documents.first { $0.origin.kind == .original } }
    private var preferred: PDFFile? {
        if let position = workspace.data.entries[paper.id]?.pdfPosition {
            if let copy = position.copy,
               let match = documents.first(where: { $0.origin.task == copy.id && $0.origin.kind.rawValue == copy.kind &&
                   $0.source == position.sha256 }) { return match }
            if let match = documents.first(where: { $0.digest == position.sha256 }) { return match }
        }
        return original ?? documents.first
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                if transfer != nil {
                    ProgressView()
                    Button("取消") { transfer?.cancel() }
                } else if let first = preferred {
                    Button {
                        open = first
                    } label: {
                        Label(first.visited == 0 ? "阅读" + first.origin.kind.label : "继续阅读", systemImage: "book")
                    }.buttonStyle(.borderedProminent).accessibilityIdentifier("openPDF")
                } else if let url = secure(paper.pdf_url) {
                    Button { download(url) } label: {
                        Label("原文 PDF", systemImage: "arrow.down.doc")
                    }.buttonStyle(.borderedProminent).accessibilityIdentifier("openPDF")
                }
                if let url = secure(paper.url) {
                    Link("出版页", destination: url).buttonStyle(.bordered)
                }
                Menu("文件选项", systemImage: "ellipsis.circle") {
                    if !documents.isEmpty {
                        Section("已下载") {
                            ForEach(documents) { item in
                                Button(item.origin.kind.label + " · 第 \(item.page) 页 · " + item.added.formatted(date: .numeric, time: .omitted)) {
                                    open = item
                                }
                            }
                        }
                    }
                    if let url = secure(paper.pdf_url) {
                        Button("从来源重新下载", systemImage: "arrow.clockwise") { download(url) }
                        Link("在 Safari 浏览原文", destination: url)
                    }
                    Button("为此论文导入 PDF", systemImage: "folder") { importing = true }
                }.disabled(transfer != nil)
            }
            if let failure { Text(failure).foregroundStyle(.red).font(.callout) }
            if let first = preferred {
                let position = first.startPosition(in: workspace.data.entries[paper.id])
                Label("\(first.origin.kind.label) · 第 \(position.page) / \(first.pages) 页 · 可离线阅读",
                      systemImage: "checkmark.circle").foregroundStyle(.secondary).font(.footnote)
            }
        }
        .fullScreenCover(item: $open) { PDFReader(file: $0) }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.pdf]) { result in
            do { incoming = IncomingPDF(url: try result.get(), initial: paper) }
            catch { failure = error.localizedDescription }
        }
        .modifier(PDFImportPresenter(incoming: $incoming))
        .onDisappear { transfer?.cancel() }
    }

    private func download(_ url: URL) {
        fetch { try await workspace.pdfs.publisher(url, paper: paper) }
    }

    private func fetch(_ get: @escaping @MainActor () async throws -> PDFFile) {
        guard transfer == nil else { return }
        failure = nil
        transfer = Task {
            defer { transfer = nil }
            do {
                let file = try await get()
                try await workspace.refreshFiles()
                try Task.checkCancellation()
                open = file
            } catch {
                guard !Task.isCancelled else { return }
                failure = error.localizedDescription
            }
        }
    }
}
