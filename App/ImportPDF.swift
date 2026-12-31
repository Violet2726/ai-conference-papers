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
    @State private var query = ""
    @State private var searching = false
    @State private var saving = false
    @State private var error: String?
    @State private var message: String?

    init(request: IncomingPDF, ready: @escaping (PDFFile) -> Void) {
        self.request = request
        self.ready = ready
        _selected = State(initialValue: request.initial)
    }

    private var text: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Label {
                        Text(verbatim: request.existing?.origin.title ?? request.url.lastPathComponent)
                            .lineLimit(3).truncationMode(.middle)
                    } icon: { Image(systemName: "doc.richtext") }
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
                    if searching { ProgressView("正在检索本机目录") }
                    else if let message { Text(message).foregroundStyle(.secondary) }
                    else if candidates.contains(where: { $0.id == selected?.id }) && candidates.count == 1 {
                        Label("与已选论文匹配", systemImage: "checkmark").foregroundStyle(.secondary)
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
            .navigationTitle(request.existing == nil ? "导入 PDF" : "关联论文")
            .navigationBarTitleDisplayMode(.inline)
            .searchPresentationToolbarBehavior(.avoidHidingContent)
            .disabled(saving)
            .interactiveDismissDisabled(saving)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }.disabled(saving)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(request.existing == nil ? "导入" : "关联") { save() }
                        .disabled(saving || (request.existing != nil && selected == nil))
                        .accessibilityIdentifier("confirmPDFImport")
                }
            }
            .overlay { if saving { ProgressView("检查文件") } }
            .task(id: text) { await search() }
        }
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

    private func search() async {
        candidates = []
        message = nil
        searching = true
        let term = text
        defer { if !Task.isCancelled { searching = false } }
        do {
            let found: [Paper]
            if term.isEmpty {
                let (title, lines) = try await DocumentAnalysis(url: request.url).titleEvidence()
                found = try await workspace.catalog.suggestedPapers(metadata: title, lines: lines)
            } else {
                try await Task.sleep(for: .milliseconds(250))
                found = try await workspace.catalog.search(Query(term), limit: 30).items
            }
            try Task.checkCancellation()
            candidates = found
        } catch { if !Task.isCancelled { message = error.localizedDescription } }
    }

    private func save() {
        guard !saving else { return }
        saving = true
        error = nil
        Task {
            defer { saving = false }
            do {
                let file: PDFFile
                if let existing = request.existing {
                    guard let selected else { return }
                    file = try await workspace.pdfs.associate(existing, with: selected)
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
