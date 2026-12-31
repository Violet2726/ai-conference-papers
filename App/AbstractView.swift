import SwiftUI
import PapersCore

struct AbstractView: View {
    private enum Mode: String, CaseIterable { case original = "原文", translation = "译文", compare = "对照" }
    @Environment(Workspace.self) private var workspace
    let paper: Paper
    var matches: SearchEvidence? = nil
    @State private var mode = Mode.original
    @State private var selected = ""
    @State private var digest = ""
    @State private var added = false

    private func excerpt(_ text: String, translated: Bool) {
        Task {
            do {
                try await workspace.appendExcerpt(text, page: nil, to: paper, label: translated ? "译文" : "原文")
                added = true
            } catch { workspace.handle(error) }
        }
    }

    private var records: [Translation] {
        workspace.data.translations.filter { $0.paperId == paper.id && $0.sourceHash == digest }.sorted {
            if $0.retainedOnly != $1.retainedOnly { return !$0.retainedOnly }
            return $0.created > $1.created
        }
    }

    var body: some View {
        let choices = records
        let active = choices.first { $0.id == selected } ?? choices.first
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("摘要").font(.headline).accessibilityAddTraits(.isHeader)
                Spacer()
                if let active {
                    Menu(active.model, systemImage: "character.book.closed") {
                        ForEach(choices) { item in
                            Button {
                                selected = item.key
                                mode = .translation
                            } label: {
                                if active.id == item.id { Label(item.model, systemImage: "checkmark") }
                                else { Text(verbatim: item.model) }
                            }
                        }
                    }.labelStyle(.iconOnly)
                }
            }
            if active != nil {
                Picker("摘要版本", selection: $mode) {
                    ForEach(Mode.allCases, id: \.self) { item in Text(item.rawValue).tag(item) }
                }.pickerStyle(.segmented)
            }
            if mode != .translation || active == nil {
                if let abstract = paper.abstract, !abstract.isEmpty {
                    ResearchText(text: abstract, matches: matches?.matches ?? []) { excerpt($0, translated: false) }
                } else {
                    Text("此版本没有可核实的摘要。").foregroundStyle(.secondary)
                }
            }
            if mode != .original, let active {
                if mode == .compare { Divider() }
                TranslatedAbstract(item: active, annotate: { excerpt($0, translated: true) })
            }
        }
        .sensoryFeedback(.success, trigger: added) { _, new in new }
        .overlay(alignment: .bottom) {
            if added {
                Label("已添加到笔记", systemImage: "checkmark")
                    .font(.callout.weight(.medium)).padding(.horizontal, 16).padding(.vertical, 10)
                    .background(.regularMaterial, in: .capsule).allowsHitTesting(false)
                    .task {
                        try? await Task.sleep(for: .seconds(1.5))
                        if !Task.isCancelled { added = false }
                    }
            }
        }
        .task(id: paper.id) {
            if let bytes = try? paper.summarySourceBytes() { digest = fingerprint(bytes) }
        }
    }
}

private struct TranslatedAbstract: View {
    let item: Translation
    var annotate: (@MainActor (String) -> Void)? = nil
    @ScaledMetric(relativeTo: .body) private var leading = 6

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(verbatim: item.title).font(.headline).textSelection(.enabled)
            if item.retainedOnly {
                Label("仅保留原文，未生成译文。", systemImage: "exclamationmark.triangle")
                    .font(.callout).foregroundStyle(.orange)
            }
            if !item.abstract.isEmpty {
                if let annotate {
                    ResearchText(text: item.abstract, translated: true, annotate: annotate)
                } else {
                    Text(verbatim: item.abstract).lineSpacing(leading).textSelection(.enabled)
                }
            }
            ForEach(Array(item.signals.enumerated()), id: \.offset) { _, reason in
                Label(reviewLabel(reason.code), systemImage: "info.circle").font(.callout)
            }
            Text(verbatim: item.model + " · " + Date(timeIntervalSince1970: Double(item.created) / 1000)
                .formatted(date: .abbreviated, time: .omitted)).font(.footnote).foregroundStyle(.secondary)
        }
    }
}

struct StoredTranslationView: View {
    let item: Translation
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    @State private var paper: Paper?
    @State private var same = false
    @State private var removing = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                TranslatedAbstract(item: item)
                if let paper {
                    Divider()
                    if !same { Label("此译文所用原文已与当前目录不同。", systemImage: "exclamationmark.circle") }
                    NavigationLink { PaperView(card: paper, catalog: workspace.catalog) } label: {
                        Label("查看当前论文", systemImage: "doc.text")
                    }
                    if same, let abstract = paper.abstract {
                        Text(verbatim: abstract).font(.system(.body, design: .serif)).lineSpacing(5).textSelection(.enabled)
                    }
                }
            }.frame(maxWidth: .infinity, alignment: .leading).padding(20)
        }
        .navigationTitle("摘要译文").navigationBarTitleDisplayMode(.inline)
        .task {
            paper = try? await workspace.catalog.paper(id: item.paperId)
            if let bytes = try? paper?.summarySourceBytes() { same = fingerprint(bytes) == item.sourceHash }
        }
        .toolbar {
            ShareLink(item: item.title + "\n\n" + item.abstract)
            Menu("更多操作", systemImage: "ellipsis") {
                Button("从书库移除译文", role: .destructive) { removing = true }
            }
        }
        .confirmationDialog("从书库移除这份译文？", isPresented: $removing, titleVisibility: .visible) {
            Button("移除译文", role: .destructive) {
                Task {
                    do {
                        try await workspace.store.remove(.translation(item))
                        try await workspace.changed()
                        dismiss()
                    } catch { workspace.handle(error) }
                }
            }
        } message: { Text("移除操作将同步到同一账号下的设备，不影响云端任务。") }
    }
}
