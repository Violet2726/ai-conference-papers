import SwiftUI
import PapersCore

struct PaperLink: View {
    @Environment(Workspace.self) private var workspace
    let card: Paper
    var note: String? = nil
    var evidence: SearchEvidence? = nil

    var body: some View {
        let entry = workspace.data.entries[card.id]
        NavigationLink(value: card) {
            VStack(alignment: .leading, spacing: 5) {
                PaperRow(paper: card, evidence: evidence, marked: (entry?.saved ?? 0) > 0, read: entry?.read == true)
                if let line = evidence?.abstractLine {
                    Text(line).font(.subheadline).foregroundStyle(.secondary).lineLimit(3)
                }
                if let note, !note.isEmpty {
                    Text(verbatim: note).lineLimit(3).font(.callout).foregroundStyle(.secondary)
                }
                if let tags = entry?.tags, !tags.isEmpty {
                    Text(tags.map { "#" + $0 }.joined(separator: "  ")).lineLimit(2).font(.footnote).foregroundStyle(.secondary)
                }
            }
        }
        .swipeActions(edge: .trailing) {
            BookmarkButton(card: card).tint(.indigo)
        }
        .swipeActions(edge: .leading) {
            ReadButton(card: card).tint(.teal)
        }
        .contextMenu {
            BookmarkButton(card: card)
            ReadButton(card: card)
            ShareLink(item: card.title)
        }
    }
}

struct BookmarkButton: View {
    @Environment(Workspace.self) private var workspace
    let card: Paper

    var body: some View {
        let marked = (workspace.data.entries[card.id]?.saved ?? 0) > 0
        Button(marked ? "取消收藏" : "收藏", systemImage: marked ? "bookmark.fill" : "bookmark") {
            Task { await workspace.bookmark(card) }
        }
        .sensoryFeedback(.selection, trigger: marked)
        .accessibilityIdentifier(marked ? "unbookmark" : "bookmark")
    }
}

struct ReadButton: View {
    @Environment(Workspace.self) private var workspace
    let card: Paper
    var body: some View {
        let read = workspace.data.entries[card.id]?.read ?? false
        Button(read ? "标为未读" : "标为已读", systemImage: read ? "circle" : "checkmark.circle") {
            Task { await workspace.markRead(card) }
        }
        .accessibilityIdentifier("toggleRead")
    }
}

struct LibraryView: View {
    private enum Shelf: String, CaseIterable {
        case saved = "收藏", recent = "最近", notes = "笔记", read = "已读"
    }
    @Environment(Workspace.self) private var workspace
    @Binding var account: Bool
    let repeatSearch: (Query) -> Void
    @State private var shelf = Shelf.saved
    @State private var text = ""
    @State private var tag: String?
    @State private var citations: CitationSelection?

    private struct CitationSelection: Identifiable {
        let id = UUID()
        let papers: [Paper]
        let excluded: Int
    }

    private var entries: [LibraryEntry] {
        let shelf = self.shelf
        let needle = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return workspace.data.entries.values.filter { entry in
            if let tag, entry.tags?.contains(tag) != true { return false }
            let inside = switch shelf {
            case .saved: entry.saved > 0
            case .recent: entry.opened > 0
            case .notes: !entry.note.isEmpty
            case .read: entry.read
            }
            guard inside else { return false }
            if needle.isEmpty { return true }
            let card = entry.card
            let fields = [card.title, card.id, card.venue, entry.note] + card.authors + (entry.tags ?? [])
            return fields.contains { $0.localizedStandardContains(needle) }
        }.sorted {
            func rank(_ entry: LibraryEntry) -> Int {
                switch shelf {
                case .recent: entry.opened
                case .saved: entry.saved
                default: entry.modified
                }
            }
            return (rank($0), $0.id) > (rank($1), $1.id)
        }
    }

    var body: some View {
        let rows = entries
        let tags = Set(workspace.data.entries.values.flatMap { $0.tags ?? [] }).sorted()
        NavigationStack {
            List {
                Section {
                    Picker("书库分类", selection: $shelf) {
                        ForEach(Shelf.allCases, id: \.self) { Text($0.rawValue).tag($0) }
                    }.pickerStyle(.segmented).padding(.vertical, 5)
                    if let tag {
                        Button("移除筛选 · " + tag, systemImage: "xmark.circle.fill") { self.tag = nil }
                    }
                    if !workspace.data.conflicts.isEmpty || workspace.expired {
                        Button("需处理同步问题", systemImage: "exclamationmark.circle") { account = true }
                    }
                }.listRowSeparator(.hidden)
                if tag == nil && text.isEmpty && shelf == .saved {
                    NavigationLink { DownloadsView() } label: {
                        Label("离线 PDF", systemImage: "arrow.down.doc").badge(workspace.documents.count)
                    }.accessibilityIdentifier("downloads")
                    if !workspace.data.queries.isEmpty {
                        NavigationLink { SavedSearches(choose: repeatSearch) } label: {
                            Label("已存检索", systemImage: "text.magnifyingglass").badge(workspace.data.queries.count)
                        }.accessibilityIdentifier("savedSearches")
                    }
                }
                if shelf == .recent && text.isEmpty && tag == nil && !workspace.data.queries.isEmpty {
                    Section("检索记录") {
                        ForEach(workspace.data.queries.sorted { ($0.pinned ? 1 : 0, $0.at) > ($1.pinned ? 1 : 0, $1.at) }.prefix(6)) { saved in
                            Button { repeatSearch(saved.query) } label: {
                                Label(saved.query.title, systemImage: saved.pinned ? "pin" : "clock")
                                    .lineLimit(2)
                            }
                        }
                    }
                }
                if rows.isEmpty {
                    ContentUnavailableView {
                        Label(text.isEmpty ? "暂无" + shelf.rawValue + "论文" : "未找到论文", systemImage: "books.vertical")
                    } description: {
                        Text(tag != nil || !text.isEmpty ? "试试移除标签或更换关键词。" : "在检索结果上左滑收藏，或打开论文记录笔记。")
                    }.listRowSeparator(.hidden)
                } else {
                    Section("\(rows.count.formatted()) 篇") {
                        ForEach(rows) { entry in
                            PaperLink(card: entry.card, note: shelf == .notes ? entry.note : nil)
                                .accessibilityIdentifier("saved-" + entry.id)
                        }
                    }
                }
            }
            .navigationTitle("书库")
            .listStyle(.plain)
            .refreshable { await workspace.sync() }
            .sheet(item: $citations) { selection in
                CitationSheet(papers: selection.papers, excluded: selection.excluded)
            }
            .searchable(text: $text, prompt: "在书库中查标题、作者、标签和笔记")
            .searchPresentationToolbarBehavior(.avoidHidingContent)
            .navigationDestination(for: Paper.self) { PaperView(card: $0, catalog: workspace.catalog) }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { AccountButton(presented: $account) }
                if !rows.isEmpty {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button("导出当前书目的引用", systemImage: "text.quote") {
                            let papers = rows.filter { $0.snapshot == workspace.pin }.map(\.card)
                            citations = CitationSelection(papers: papers, excluded: rows.count - papers.count)
                        }.accessibilityIdentifier("libraryReferences")
                    }
                }
                if !tags.isEmpty {
                    ToolbarItem(placement: .topBarTrailing) {
                        Menu("标签", systemImage: tag == nil ? "tag" : "tag.fill") {
                            Button("全部标签") { tag = nil }
                            ForEach(tags, id: \.self) { value in
                                Button(value) { tag = value }
                            }
                        }
                    }
                }
            }
        }
    }
}

struct NoteEditor: View {
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    let card: Paper
    var reader: ReadingSession?
    @State private var note = ""
    @State private var tag = ""
    @State private var version = 0
    @State private var saved = ""
    @State private var message: String?
    @State private var writing = false
    @State private var ready = false

    private var entry: LibraryEntry? { workspace.data.entries[card.id] }
    private var dirty: Bool { saved != note }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text(card.title).font(.subheadline).foregroundStyle(.secondary).lineLimit(3)
                    TextEditor(text: $note).font(.body).frame(minHeight: 205).accessibilityIdentifier("note")
                } footer: {
                    Text(message ?? (dirty ? "正在保存…" : "已在本机保存"))
                        .foregroundStyle(message == nil ? Color.secondary : Color.red)
                }
                if let entry, version != entry.version && entry.note != saved && entry.note != note {
                    Section("书库中的新版本") {
                        Text(verbatim: entry.note).textSelection(.enabled)
                        Button("以新版本为基础继续编辑") {
                            note = entry.note + (note.isEmpty ? "" : "\n\n" + note)
                            version = entry.version
                            saved = entry.note
                            message = nil
                        }
                    }
                }
                if ready && !dirty && !writing && !note.isEmpty {
                    ExcerptLinks(paper: card.id, note: note, reader: reader)
                }
                Section("标签") {
                    HStack {
                        TextField("添加标签", text: $tag).onSubmit { addTag() }
                            .textInputAutocapitalization(.never).autocorrectionDisabled()
                            .accessibilityIdentifier("tagField")
                        Button("添加") { addTag() }
                            .buttonStyle(.borderless).accessibilityIdentifier("addTag")
                            .disabled(tag.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                    ForEach(entry?.tags ?? [], id: \.self) { label in
                        Button { toggle(label) } label: {
                            HStack { Text(label); Spacer(); Image(systemName: "xmark.circle") }
                        }.accessibilityLabel("移除标签 " + label).accessibilityIdentifier("tag-" + label)
                    }
                }
            }
            .navigationTitle("笔记与标签").navigationBarTitleDisplayMode(.inline)
            .interactiveDismissDisabled(dirty || writing)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成") { Task { await flush(); if !dirty { dismiss() } } }.disabled(writing)
                        .accessibilityIdentifier("finishNote")
                }
                if message != nil && dirty {
                    ToolbarItem(placement: .cancellationAction) {
                        Menu("更多", systemImage: "ellipsis") {
                            ShareLink(item: note)
                            Button("放弃未保存的修改", role: .destructive) { dismiss() }
                        }
                    }
                }
            }
        }
        .onAppear {
            guard !ready else { return }
            note = entry?.note ?? ""
            saved = note
            version = entry?.version ?? 0
            ready = true
        }
        .task(id: note) {
            guard ready && dirty else { return }
            do { try await Task.sleep(for: .milliseconds(450)) } catch { return }
            await flush()
        }
        .onChange(of: phase) { _, value in if value != .active { Task { await flush() } } }
    }

    private func flush() async {
        guard dirty, !writing else { return }
        writing = true
        do {
            while dirty {
                let text = note
                try await workspace.saveNote(text, to: card, version: version)
                saved = text
                version += 1
                message = nil
            }
        } catch { message = error.localizedDescription }
        writing = false
    }

    private func addTag() {
        let label = tag.trimmingCharacters(in: .whitespacesAndNewlines)
        if !label.isEmpty && entry?.tags?.contains(label) != true { toggle(label) }
        tag = ""
    }

    private func toggle(_ label: String) {
        Task {
            do { try await workspace.toggleTag(label, card: card) }
            catch { message = error.localizedDescription }
        }
    }
}
