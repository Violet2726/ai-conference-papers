import SwiftUI
import PapersCore

struct PaperLink: View {
    @Environment(Workspace.self) private var workspace
    let card: Paper
    var note: String? = nil
    var evidence: SearchEvidence? = nil
    var origin: Query? = nil

    var body: some View {
        let entry = workspace.data.entries[card.id]
        NavigationLink {
            PaperView(card: card, catalog: workspace.catalog, origin: origin, matches: evidence)
        } label: {
            VStack(alignment: .leading, spacing: 5) {
                PaperRow(paper: card, evidence: evidence, marked: (entry?.saved ?? 0) > 0, read: entry?.read == true)
                if let line = evidence?.abstractLine {
                    Text(line).font(.subheadline).foregroundStyle(.secondary).lineLimit(3)
                }
                if let note, !note.isEmpty {
                    Text(verbatim: PDFExcerpt.preview(note)).lineLimit(3).font(.callout).foregroundStyle(.secondary)
                }
                if let tags = entry?.tags, !tags.isEmpty {
                    Text(tags.map { "#" + $0.text }.joined(separator: "  ")).lineLimit(2).font(.footnote).foregroundStyle(.secondary)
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

private extension LibraryShelf {
    var label: String {
        switch self {
        case .saved: "收藏"
        case .recent: "最近"
        case .notes: "笔记"
        case .read: "已读"
        }
    }
}

struct LibraryView: View {
    private struct Request: Equatable {
        let revision: UUID
        let shelf: LibraryShelf
        let tag: LibraryText?
        let text: String
    }
    @State private var result: (request: Request, entries: [LibraryEntry], tags: [LibraryText])?
    @Environment(Workspace.self) private var workspace
    @Binding var account: Bool
    let repeatSearch: (Query) -> Void
    @State private var shelf = LibraryShelf.saved
    @State private var text = ""
    @State private var tag: LibraryText?
    @State private var citations: CitationSelection?

    private struct CitationSelection: Identifiable {
        let id = UUID()
        let papers: [Paper]
        let excluded: Int
    }

    var body: some View {
        let request = Request(revision: workspace.data.entryRevision, shelf: shelf, tag: tag, text: text)
        let current = result?.request == request
        let rows = result?.entries ?? []
        let tags = result?.tags ?? []
        NavigationStack {
            List {
                Section {
                    Picker("书库分类", selection: $shelf) {
                        ForEach(LibraryShelf.allCases, id: \.self) { Text($0.label).tag($0) }
                    }.pickerStyle(.segmented).padding(.vertical, 5)
                    if let tag {
                        Button("移除筛选 · " + tag.text, systemImage: "xmark.circle.fill") { self.tag = nil }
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
                if !current && rows.isEmpty {
                    ProgressView().frame(maxWidth: .infinity).listRowSeparator(.hidden)
                } else if rows.isEmpty {
                    ContentUnavailableView {
                        Label(text.isEmpty ? "暂无" + shelf.label + "论文" : "未找到论文", systemImage: "books.vertical")
                    } description: {
                        Text(tag != nil || !text.isEmpty ? "试试移除标签或更换关键词。" : "在检索结果上左滑收藏，或打开论文记录笔记。")
                    }.listRowSeparator(.hidden)
                } else {
                    Section("\(rows.count.formatted()) 篇") {
                        ForEach(rows) { entry in
                            PaperLink(card: entry.card, note: shelf == .notes || !text.isEmpty ? entry.note : nil)
                                .accessibilityIdentifier("saved-" + entry.id)
                                .allowsHitTesting(current)
                        }
                    }
                }
            }
            .task(id: request) {
                guard !current else { return }
                do {
                    if !request.text.isEmpty { try await Task.sleep(for: .milliseconds(120)) }
                    let started = ContinuousClock.now
                    let selected = try await request.shelf.select(workspace.data, tag: request.tag, text: request.text)
                    try Task.checkCancellation()
                    guard request.revision == workspace.data.entryRevision else { return }
                    result = (request, selected.entries, selected.tags)
                    LocalTiming.report("Library results", since: started)
                } catch { workspace.handle(error) }
            }
            .onAppear { LocalTiming.report("Library visible") }
            .navigationTitle("书库")
            .listStyle(.plain)
            .refreshable { await workspace.sync() }
            .sheet(item: $citations) { selection in
                CitationSheet(papers: selection.papers, excluded: selection.excluded)
            }
            .searchable(text: $text, prompt: "在\(shelf.label)中查论文、标签或笔记")
            .searchPresentationToolbarBehavior(.avoidHidingContent)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { AccountButton(presented: $account) }
                if !rows.isEmpty {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button("导出当前书目的引用", systemImage: "text.quote") {
                            let papers = rows.filter { $0.snapshot == workspace.pin }.map(\.card)
                            citations = CitationSelection(papers: papers, excluded: rows.count - papers.count)
                        }.accessibilityIdentifier("libraryReferences").disabled(!current)
                    }
                }
                if !tags.isEmpty {
                    ToolbarItem(placement: .topBarTrailing) {
                        Menu("标签", systemImage: tag == nil ? "tag" : "tag.fill") {
                            Button("全部标签") { tag = nil }
                            ForEach(tags, id: \.self) { value in
                                Button(value.text) { tag = value }
                            }
                        }
                    }
                }
            }
        }
    }
}
