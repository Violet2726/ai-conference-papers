import SwiftUI
import PapersCore

struct NoteEditor: View {
    private enum Focus { case note, tag }
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @FocusState private var focus: Focus?
    let card: Paper
    var reader: ReadingSession?
    @State private var draft = LibraryText()
    @State private var editingSource = false
    @State private var notation: MathText?
    @State private var tag = ""
    @State private var version = 0
    @State private var saved = LibraryText()
    @State private var message: String?
    @State private var tagError: String?
    @State private var writing = false
    @State private var tagging = false
    @State private var ready = false
    @State private var suggestions = [LibraryText]()

    private var entry: LibraryEntry? { workspace.data.entries[card.id] }
    private var note: String { draft.text }
    private var stored: LibraryText { LibraryText(entry?.note ?? "") }
    private var dirty: Bool { saved != draft }
    private var label: String { tag.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var changedElsewhere: Bool {
        dirty && !writing && stored != saved && stored != draft
    }

    var body: some View {
        let reading = PDFExcerpt.preview(note)
        NavigationStack {
            Form {
                Section {
                    Text(verbatim: card.title).font(.subheadline).foregroundStyle(.secondary).lineLimit(2)
                    if let names = entry?.tags, !names.isEmpty { tags(names) }
                    if !editingSource && !dirty && (reading != note || notation != nil) {
                        if let notation, notation.source.utf8.elementsEqual(reading.utf8) {
                            ResearchText(note: notation)
                        } else {
                            Text(verbatim: reading)
                                .font(.body).textSelection(.enabled)
                                .accessibilityIdentifier("notePreview")
                        }
                        Button("编辑笔记", systemImage: "square.and.pencil") {
                            editingSource = true
                        }
                    } else {
                        TextEditor(text: $draft.text)
                            .font(.body).frame(minHeight: 174).focused($focus, equals: .note)
                            .accessibilityLabel("论文笔记").accessibilityIdentifier("note")
                            .onAppear { if editingSource { focus = .note } }
                    }
                } footer: {
                    HStack {
                        Text(message ?? (dirty || writing ? "正在保存…" : "已在本机保存"))
                            .foregroundStyle(message == nil ? Color.secondary : .red)
                        if note.utf16.count >= 56_000 {
                            Spacer()
                            Text("\(note.utf16.count.formatted()) / 64,000").monospacedDigit()
                        }
                    }
                }
                if changedElsewhere { review }
                tagField
                if ready && !dirty && !writing && !note.isEmpty && label.isEmpty {
                    ExcerptLinks(paper: card.id, note: note, reader: reader)
                }
            }
            .scrollDismissesKeyboard(.interactively)
            // Reserve scroll space for the actions, including while the
            // keyboard moves between a multiline note and a single-line tag.
            .safeAreaBar(edge: .bottom, alignment: .trailing, spacing: 0) { inputActions }
            .navigationTitle("笔记与标签").navigationBarTitleDisplayMode(.inline)
            .interactiveDismissDisabled(dirty || writing || tagging || !label.isEmpty)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成") { finish() }
                        .disabled(writing || tagging)
                        .accessibilityIdentifier("finishNote")
                }
                if !note.isEmpty || dirty {
                    ToolbarItem(placement: .topBarLeading) {
                        Menu("笔记操作", systemImage: "ellipsis") {
                            if !note.isEmpty {
                                ShareLink(item: reading) { Label("分享笔记", systemImage: "square.and.arrow.up") }
                            }
                            if (message != nil || changedElsewhere) && dirty {
                                Button("放弃未保存的修改", role: .destructive) { dismiss() }
                            }
                        }
                    }
                }
            }
        }
        .onAppear {
            guard !ready else { return }
            acceptCurrent()
            ready = true
        }
        .onChange(of: entry) {
            guard ready, !writing else { return }
            if !dirty || draft == stored { acceptCurrent() }
            else if saved == stored { version = entry?.version ?? 0 }
        }
        .onChange(of: focus) { _, target in
            if target == .note { editingSource = true }
        }
        .task { suggestions = await workspace.data.commonTags() }
        .task(id: draft) {
            guard ready && dirty else { return }
            do { try await Task.sleep(for: .milliseconds(450)) } catch { return }
            await flush()
        }
        .onChange(of: phase) { _, value in if value != .active { Task { await flush() } } }
    }

    @ViewBuilder private var inputActions: some View {
        if let field = focus {
            GlassEffectContainer {
                HStack(spacing: 12) {
                    if field == .note {
                        Button("添加标签", systemImage: "tag") { focus = .tag }
                            .accessibilityIdentifier("focusTag")
                    } else {
                        Button("编辑笔记", systemImage: "square.and.pencil") {
                            editingSource = true
                            focus = .note
                        }
                        .accessibilityIdentifier("focusNote")
                    }
                    Button("收起键盘", systemImage: "keyboard.chevron.compact.down") { focus = nil }
                        .accessibilityIdentifier("dismissKeyboard")
                }
                .labelStyle(.iconOnly).controlSize(.large)
                .buttonStyle(.glass).buttonBorderShape(.circle)
            }
            .padding(.horizontal).padding(.vertical, 4)
        }
    }

    private func tags(_ names: [LibraryText]) -> some View {
        ScrollView(.horizontal) {
            HStack(spacing: 20) {
                ForEach(names, id: \.self) { name in
                    Button {
                        Task { await setTag(name.text, included: false) }
                    } label: {
                        HStack(spacing: 6) {
                            Text(verbatim: name.text)
                            Image(systemName: "xmark.circle").foregroundStyle(.secondary)
                        }.frame(minHeight: 38)
                    }
                    .buttonStyle(.borderless)
                    .accessibilityLabel("移除标签 " + name.text)
                    .accessibilityIdentifier("tag-" + name.text)
                }
            }
        }.scrollIndicators(.hidden).disabled(tagging)
    }

    private var tagField: some View {
        Section {
            HStack {
                TextField("添加标签", text: $tag)
                    .focused($focus, equals: .tag)
                    .onSubmit { Task { await setTag(label, included: true) } }
                    .onChange(of: tag) { tagError = nil }
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                    .accessibilityIdentifier("tagField")
                if label.isEmpty {
                    let available = suggestions.filter { entry?.tags?.contains($0) != true }
                    if !available.isEmpty {
                        Menu("常用标签", systemImage: "tag") {
                            ForEach(available, id: \.self) { value in
                                Button(value.text) { Task { await setTag(value.text, included: true) } }
                            }
                        }.buttonStyle(.borderless)
                    }
                }
                Button("添加") { Task { await setTag(label, included: true) } }
                    .buttonStyle(.borderless).accessibilityIdentifier("addTag")
                    .disabled(label.isEmpty)
            }.disabled(tagging)
        } footer: {
            if let tagError { Text(tagError).foregroundStyle(.red) }
            else if entry?.saved ?? 0 == 0 {
                Text("添加标签时也会收藏这篇论文。")
            }
        }
    }

    private var review: some View {
        Section("书库中的新版本") {
            let text = entry?.note ?? ""
            Text(verbatim: text.isEmpty ? "笔记已移除" : text).textSelection(.enabled)
            Button("采用书库中的内容", role: .destructive) { acceptCurrent() }
            Button(text.isEmpty ? "保留本机文字" : "把本机文字接在新版本后") {
                let local = note
                acceptCurrent()
                draft.text = [text, local].filter { !$0.isEmpty }.joined(separator: "\n\n")
                Task { await flush() }
            }
        }
    }

    private func acceptCurrent() {
        draft = stored
        saved = draft
        // Parse the saved reading once. Typing and automatic saves stay
        // in the literal editor, including any private passage locators.
        if !editingSource {
            let parsed = try? MathText(PDFExcerpt.preview(note))
            notation = parsed?.formulas.isEmpty == false ? parsed : nil
        }
        version = entry?.version ?? 0
        message = nil
    }

    private func finish() {
        focus = nil
        Task {
            await flush()
            guard !writing, !dirty else { return }
            if !label.isEmpty { await setTag(label, included: true) }
            if !tagging && label.isEmpty && !dirty { dismiss() }
        }
    }

    private func flush() async {
        guard dirty, !writing else { return }
        writing = true
        defer { writing = false }
        do {
            while dirty {
                let change = draft
                version = try await workspace.saveNote(change.text, to: card, replacing: saved.text, version: version)
                saved = change
                message = nil
            }
        } catch { message = error.localizedDescription }
    }

    private func setTag(_ value: String, included: Bool) async {
        guard !tagging && !value.isEmpty else { return }
        tagging = true
        defer { tagging = false }
        do {
            try await workspace.setTag(value, included: included, card: card)
            if included && label.utf8.elementsEqual(value.utf8) { tag = "" }
            tagError = nil
        } catch { tagError = error.localizedDescription }
    }
}

private extension LibrarySnapshot {
    @concurrent
    func commonTags() async -> [LibraryText] {
        var uses = [LibraryText: Int]()
        for entry in entries.values {
            if Task.isCancelled { return [] }
            for name in entry.tags ?? [] { uses[name, default: 0] += 1 }
        }
        let ordered = uses.sorted { $0.value != $1.value ? $0.value > $1.value : $0.key < $1.key }
        return ordered.prefix(18).map(\.key)
    }
}
