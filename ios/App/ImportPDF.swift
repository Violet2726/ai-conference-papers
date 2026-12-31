import SwiftUI
import PapersCore

struct IncomingPDF: Identifiable {
    let id = UUID()
    let url: URL
    var existing: PDFFile?
    var initial: Paper?
}

struct PDFImportPresenter: ViewModifier {
    @Binding var incoming: IncomingPDF?
    @State private var prepared: PDFFile?
    @State private var viewing: PDFFile?

    func body(content: Content) -> some View {
        content
            .sheet(item: $incoming, onDismiss: {
                viewing = prepared
                prepared = nil
            }) { request in
                ImportPDF(request: request) { file in prepared = file }
            }
            .fullScreenCover(item: $viewing) { PDFReader(file: $0) }
    }
}

private struct ImportPDF: View {
    let request: IncomingPDF
    let ready: (PDFFile) -> Void
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    @State private var selected: Paper?
    @State private var candidates = [Paper]()
    @State private var printed = Set<String>()
    @State private var query = ""
    @State private var searching = true
    @State private var localOnly = false
    @State private var replacing = false
    @State private var saving = false
    @State private var error: String?
    @State private var message: String?

    init(request: IncomingPDF, ready: @escaping (PDFFile) -> Void) {
        self.request = request
        self.ready = ready
        _selected = State(initialValue: request.initial)
    }

    private var text: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }

    private var canRestrict: Bool {
        let count = workspace.downloads.editions.count
        return count > 0 && count < workspace.catalog.info.editions.count
    }

    private var lookup: Query {
        var result = Query(text)
        if canRestrict && localOnly { result.editions = workspace.downloads.editions.sorted() }
        return result
    }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    if let file = request.existing {
                        DisclosureGroup {
                            Text(verbatim: file.digest).font(.caption.monospaced()).textSelection(.enabled)
                                .accessibilityLabel("SHA-256 " + file.digest)
                            if let paper = file.origin.paper {
                                LabeledContent("当前关联", value: paper).textSelection(.enabled)
                            }
                        } label: {
                            Label {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(verbatim: file.origin.title).lineLimit(2)
                                    Text("\(file.pages) 页 · " + ByteCountFormatter.string(
                                        fromByteCount: Int64(file.bytes), countStyle: .file))
                                        .font(.footnote).foregroundStyle(.secondary)
                                }
                            } icon: { Image(systemName: "doc.richtext") }
                        }
                    } else {
                        Label(request.url.lastPathComponent, systemImage: "doc.richtext")
                            .lineLimit(3).truncationMode(.middle)
                    }
                    if let selected {
                        row(selected)
                        if text.isEmpty && !candidates.isEmpty && !candidates.contains(where: { $0.id == selected.id }) {
                            Label("文件题名匹配了另一条书目，请核对选择。", systemImage: "exclamationmark.triangle")
                                .font(.callout).foregroundStyle(.orange)
                        }
                    } else if request.existing == nil {
                        Text("仅保存 PDF").foregroundStyle(.secondary)
                    }
                } footer: {
                    Text("原文件不会更改。只在本机核对题名和保存副本。关联后，摘录和阅读记录将按书库设置同步。")
                }
                Section {
                    if canRestrict {
                        Toggle("仅查找已下载的届次", isOn: $localOnly)
                    }
                    if searching { ProgressView("正在匹配论文") }
                    else if let message { Text(message).foregroundStyle(.secondary) }
                    else if text.isEmpty && candidates.contains(where: { $0.id == selected?.id }) {
                        Label(confirmation,
                              systemImage: candidates.count == 1 ? "checkmark" : "person.2")
                            .foregroundStyle(.secondary).accessibilityIdentifier("titleMatches")
                    } else if candidates.isEmpty {
                        Text(text.isEmpty ? "未匹配到完整题名。可以按标题、论文 ID 或 DOI 查找。" : "未找到匹配论文。")
                            .foregroundStyle(.secondary)
                    }
                    ForEach(candidates.filter { $0.id != selected?.id }) { item in row(item) }
                } header: {
                    Text(text.isEmpty ? "题名匹配 · 请核对后关联" : "选择对应论文")
                }
                if let error { Text(error).foregroundStyle(.red) }
            }
            .scrollDismissesKeyboard(.interactively)
            .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always),
                        prompt: "查找对应论文")
            .navigationTitle(request.existing == nil ? "导入 PDF" : request.existing?.origin.paper == nil ? "关联论文" : "核对关联论文")
            .navigationBarTitleDisplayMode(.inline)
            .searchPresentationToolbarBehavior(.avoidHidingContent)
            .disabled(saving)
            .interactiveDismissDisabled(saving)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }.disabled(saving).accessibilityIdentifier("cancelPDFImport")
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(request.existing == nil ? "导入" : "关联") {
                        if request.existing?.origin.paper != nil { replacing = true }
                        else { save() }
                    }
                        .disabled(saving || (request.existing != nil &&
                            (selected == nil || request.existing?.origin.paper == selected?.id)))
                        .accessibilityIdentifier("confirmPDFImport")
                }
            }
            .confirmationDialog("更改这份本机原文的关联？", isPresented: $replacing, titleVisibility: .visible) {
                Button("更改关联") { save(replacing: request.existing?.origin.paper) }
            } message: {
                Text("原论文的笔记、云端文件和译本不会转移。此后从这份文件摘录的文字将记在新论文下。")
            }
            .overlay { if saving { ProgressView("检查文件") } }
            .task(id: lookup) { await search(lookup) }
        }
    }

    private var confirmation: String {
        if candidates.count > 1 { return "匹配多条书目，请核对题名和作者" }
        return printed.isEmpty ? "PDF 元数据题名匹配，请核对首页" : "首页题名与已选论文匹配"
    }

    private func row(_ card: Paper) -> some View {
        let chosen = selected?.id == card.id
        return Button {
            selected = chosen ? nil : card
        } label: {
            HStack {
                VStack(alignment: .leading, spacing: 5) {
                    Text(verbatim: card.venue + " " + String(card.year)).font(.subheadline).foregroundStyle(.tint)
                    Text(verbatim: card.title).font(.body.weight(.medium))
                    Text(verbatim: card.authors.joined(separator: ", ")).lineLimit(2)
                        .font(.footnote).foregroundStyle(.secondary)
                    if text.isEmpty && (!chosen || candidates.count > 1) && candidates.contains(where: { $0.id == card.id }) {
                        Text(printed.contains(card.id) ? "首页题名匹配" : "PDF 元数据题名匹配")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    if card.inactive { Text("已撤回或撤稿").foregroundStyle(.orange) }
                }
                Spacer(minLength: 4)
                Image(systemName: chosen ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(chosen ? Color.accentColor : Color.secondary)
            }.multilineTextAlignment(.leading).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(chosen ? .isSelected : [])
        .accessibilityIdentifier("associate-" + card.id)
    }

    private func search(_ requestQuery: Query) async {
        candidates = []
        printed = []
        message = nil
        searching = true
        defer { if !Task.isCancelled { searching = false } }
        do {
            let found: [Paper]
            if requestQuery.q.isEmpty {
                let (title, lines) = try await DocumentAnalysis(url: request.url).titleEvidence()
                let suggestions = try await workspace.catalog.suggestedPapers(
                    metadata: title, lines: lines, editions: requestQuery.editions
                )
                try Task.checkCancellation()
                printed = Set(suggestions.filter(\.printed).map(\.paper.id))
                found = suggestions.map(\.paper)
            } else {
                try await Task.sleep(for: .milliseconds(250))
                found = try await workspace.catalog.search(requestQuery, limit: 30, input: .text).items
            }
            try Task.checkCancellation()
            candidates = found
        } catch { if !Task.isCancelled { message = error.localizedDescription } }
    }

    private func save(replacing previous: String? = nil) {
        guard !saving else { return }
        saving = true
        error = nil
        Task {
            defer { saving = false }
            do {
                let file: PDFFile
                if let existing = request.existing {
                    guard let selected else { return }
                    file = try await workspace.pdfs.associate(existing, with: selected, replacing: previous)
                } else {
                    file = try await workspace.pdfs.importFile(request.url, paper: selected)
                }
                try await workspace.refreshFiles()
                ready(file)
                dismiss()
            } catch { self.error = error.localizedDescription }
        }
    }
}
