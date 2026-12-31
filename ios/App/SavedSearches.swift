import SwiftUI
import PapersCore

extension Query {
    var filters: String {
        let scope = editions.count > 2 ? ["\(editions.count) 届"] : editions.map {
            $0.replacingOccurrences(of: "/", with: " ").uppercased()
        }
        var names = scope + venues.map { $0.uppercased() } + years.map { String($0) }
        names.append(contentsOf: (tracks + topics + presentations).map(\.facetLabel))
        if !author.isEmpty { names.append(author) }
        if explore { names.append("探索") }
        if expand { names.append("扩展") }
        if with_abstract { names.append("有摘要") }
        if include_inactive { names.append("含撤回") }
        if sort != .relevance { names.append(sort.label) }
        return names.joined(separator: " · ")
    }
    var title: String { q.isEmpty ? filters : q }
}

struct PinSearch: View {
    let query: Query
    @Environment(Workspace.self) private var workspace
    private var saved: Bool {
        guard let normalized = try? query.libraryQuery() else { return false }
        return workspace.data.queries.contains { $0.query == normalized && $0.pinned && $0.snapshot == workspace.pin }
    }
    var body: some View {
        let pinned = saved
        Button(pinned ? "取消置顶" : "保存检索", systemImage: pinned ? "pin.slash" : "pin") {
            Task {
                do { try await workspace.remember(query, pinned: !pinned) }
                catch { workspace.handle(error) }
            }
        }
        .sensoryFeedback(.selection, trigger: pinned)
        .accessibilityIdentifier(pinned ? "unpinSearch" : "pinSearch")
    }
}

struct SavedSearches: View {
    let choose: (Query) -> Void
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""

    var body: some View {
        let searches = workspace.data.queries.filter {
            text.isEmpty || ($0.query.q + " " + $0.query.filters).localizedStandardContains(text)
        }.sorted { $0.at > $1.at }
        List {
            if searches.isEmpty { ContentUnavailableView.search(text: text) }
            section("已置顶", searches.filter(\.pinned))
            section("最近使用", searches.filter { !$0.pinned })
        }
        .navigationTitle("已存检索")
        .searchable(text: $text, prompt: "检索式、作者或会议")
    }

    @ViewBuilder private func section(_ name: String, _ rows: [SavedSearch]) -> some View {
        if !rows.isEmpty {
            Section(name) {
                ForEach(rows) { row in
                    Button {
                        dismiss()
                        choose(row.query)
                    } label: {
                        VStack(alignment: .leading, spacing: 5) {
                            Text(verbatim: row.query.title).font(.headline).lineLimit(4).foregroundStyle(.primary)
                            if !row.query.q.isEmpty && !row.query.filters.isEmpty {
                                Text(verbatim: row.query.filters).font(.subheadline).lineLimit(3).foregroundStyle(.secondary)
                            }
                            if row.snapshot != workspace.pin {
                                Label("将在新目录中运行", systemImage: "arrow.clockwise").font(.footnote)
                            }
                        }.multilineTextAlignment(.leading)
                    }
                    .swipeActions {
                        Button("删除", systemImage: "trash", role: .destructive) {
                            Task {
                                do {
                                    try await workspace.store.remove(.query(row))
                                    try await workspace.changed()
                                } catch { workspace.handle(error) }
                            }
                        }
                    }
                    .swipeActions(edge: .leading) { PinSearch(query: row.query).tint(.indigo) }
                }
            }
        }
    }
}
