import SwiftUI
import PapersCore

struct CitationSheet: View {
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @AppStorage("citation.format") private var format = CitationFormat.bibtex
    let papers: [Paper]
    let excluded: Int
    @State private var selected: Set<String>
    @State private var result: StagedExport?
    @State private var preview = ""
    @State private var copied = false
    @State private var message: String?

    init(papers: [Paper], excluded: Int = 0) {
        self.papers = papers
        self.excluded = excluded
        _selected = State(initialValue: Set(papers.map(\.id)))
    }

    private struct Request: Equatable {
        let format: CitationFormat
        let selected: Set<String>
    }

    var body: some View {
        let request = Request(format: format, selected: selected)
        NavigationStack {
            List {
                Section {
                    if typeSize > .xxLarge { formats.pickerStyle(.menu) }
                    else { formats.pickerStyle(.segmented) }
                    if papers.count > 1 {
                        NavigationLink {
                            ChooseReferences(papers: papers, selected: $selected)
                        } label: {
                            LabeledContent("选择论文", value: "\(selected.count) / \(papers.count)")
                        }
                    }
                    if let file = result?.urls.first, !selected.isEmpty {
                        ShareLink(item: file) {
                            Label("导出 \(selected.count) 篇引用", systemImage: "square.and.arrow.up")
                        }.accessibilityIdentifier("exportReferences")
                        if selected.count == 1 {
                            Button(copied ? "已复制" : "复制引用", systemImage: copied ? "checkmark" : "doc.on.doc") {
                                UIPasteboard.general.string = preview
                                copied = true
                            }
                            .sensoryFeedback(.success, trigger: copied) { _, new in new }
                        }
                    } else if let message { Text(message).foregroundStyle(.red) }
                    else if !selected.isEmpty { ProgressView("正在核对书目") }
                } footer: {
                    Text("仅包含目录书目信息，不会附带私人笔记、标签、译文或文件。")
                    if excluded > 0 { Text("已排除其他目录版本的 \(excluded) 篇论文。") }
                }
                if !preview.isEmpty {
                    Section(selected.count == 1 ? "预览" : "首篇预览") {
                        Text(verbatim: preview).font(.footnote.monospaced())
                            .textSelection(.enabled)
                            .accessibilityIdentifier("referencePreview")
                    }
                }
            }
            .navigationTitle("导出引用").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("完成") { dismiss() }.accessibilityIdentifier("closeReferences") }
            }
            .task(id: request) { await prepare(request) }
            .onDisappear { result?.clear(); result = nil }
        }
    }

    private var formats: some View {
        Picker("引用格式", selection: $format) {
            ForEach(CitationFormat.allCases) { value in Text(value.rawValue).tag(value) }
        }
    }

    private func prepare(_ request: Request) async {
        preview = ""
        copied = false
        message = nil
        result?.clear()
        result = nil
        let ids = papers.compactMap { request.selected.contains($0.id) ? $0.id : nil }
        guard let first = ids.first else { return }
        do {
            let format = request.format
            let catalog = workspace.catalog
            let bytes = try await format.bibliography(ids, in: catalog)
            let sample = ids.count == 1 ? bytes : try await format.bibliography([first], in: catalog)
            try Task.checkCancellation()
            let file = try await Task.detached(priority: .userInitiated) {
                try StagedExport.references(bytes, format: format)
            }.value
            guard !Task.isCancelled else { file.clear(); return }
            preview = String(decoding: sample, as: UTF8.self)
            result = file
        } catch {
            if !Task.isCancelled { message = error.localizedDescription }
        }
    }
}

private struct ChooseReferences: View {
    let papers: [Paper]
    @Binding var selected: Set<String>

    var body: some View {
        List(papers, selection: $selected) { paper in
            VStack(alignment: .leading, spacing: 4) {
                Text("\(paper.venue) \(String(paper.year))").font(.subheadline).foregroundStyle(.secondary)
                Text(verbatim: paper.title).lineLimit(3)
            }
        }
        .environment(\.editMode, .constant(.active))
        .navigationTitle("已选 \(selected.count) 篇")
        .toolbar {
            Button(selected.count == papers.count ? "全不选" : "全选") {
                selected = selected.count == papers.count ? [] : Set(papers.map(\.id))
            }
        }
    }
}
