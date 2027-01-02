import SwiftUI
import PapersCore

/// Each drill-down keeps its own query, filters and scroll position on the same stack.
struct LinkedSearch: View {
    @State private var search: CatalogSearch

    init(query: Query) {
        _search = State(initialValue: CatalogSearch(query))
    }

    init(author: String) {
        var value = Query()
        value.author = author
        value.sort = .year
        self.init(query: value)
    }

    init(topic: String) {
        var value = Query()
        value.topics = [topic]
        value.sort = .year
        self.init(query: value)
    }

    var body: some View {
        SearchView(search: search, linked: true)
            .toolbar(.hidden, for: .tabBar)
    }
}

struct PaperByline: View {
    let paper: Paper
    let matches: [SearchMatch]
    var compact = false

    /// A late match must remain visible in two lines. Never reorder or deduplicate
    /// credited authors. The full names and order stay available from the paper.
    private var byline: AttributedString {
        let indices = Set(matches.compactMap(\.author_index))
        let names = paper.authors
        guard let hit = indices.filter({ names.indices.contains($0) }).min() else {
            return AttributedString(names.prefix(compact ? 8 : 14).joined(separator: ", ") +
                                    (names.count > (compact ? 8 : 14) ? ", …" : ""))
        }
        let start = compact || hit > 6 ? hit : 0
        let stop = min(names.count, start + (compact ? 6 : 14))
        var result = AttributedString(start == 0 ? "" : "… ")
        for index in start..<stop {
            if index > start { result.append(AttributedString(", ")) }
            var name = AttributedString(names[index])
            if indices.contains(index) {
                name.inlinePresentationIntent = .stronglyEmphasized
                name.foregroundColor = Color.accentColor
            }
            result.append(name)
        }
        if stop < names.count { result.append(AttributedString(", …")) }
        return result
    }

    var body: some View {
        Text(byline).lineLimit(compact ? 2 : 3).multilineTextAlignment(.leading)
    }
}

struct AuthorLink: View {
    let paper: Paper
    let matches: [SearchMatch]

    var body: some View {
        if !paper.authors.isEmpty {
            NavigationLink {
                if paper.authors.count == 1, let author = paper.authors.first {
                    LinkedSearch(author: author)
                } else {
                    Authors(paper: paper, matches: matches)
                }
            } label: {
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 4) {
                        PaperByline(paper: paper, matches: matches)
                        if paper.authors.count > 7 {
                            Text("全部 \(paper.authors.count) 位作者").font(.footnote.weight(.medium))
                        }
                    }
                    Spacer(minLength: 0)
                    Image(systemName: "chevron.right").font(.footnote.weight(.semibold))
                        .foregroundStyle(.tertiary).accessibilityHidden(true)
                }
                .foregroundStyle(.secondary)
                .frame(minHeight: 44)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("authors")
            .accessibilityHint("按作者检索其他论文")
            .contextMenu {
                Button("复制全部署名", systemImage: "doc.on.doc") {
                    UIPasteboard.general.string = paper.authors.joined(separator: ", ")
                }
            }
        }
    }
}

private struct Authors: View {
    let paper: Paper
    let matches: [SearchMatch]
    @State private var text = ""

    var body: some View {
        let authors = paper.authors
        let hits = Set(matches.compactMap(\.author_index))
        let filtered = try? SearchEvidence.authorIndices(authors, matching: text)
        let rows = filtered ?? Array(authors.indices)
        List {
            if filtered == nil {
                Text("暂时无法筛选，已显示全部署名。").foregroundStyle(.secondary)
            }
            if rows.isEmpty {
                ContentUnavailableView.search(text: text)
                    .accessibilityIdentifier("noAuthors")
            } else {
                Section {
                    ForEach(rows, id: \.self) { index in
                        NavigationLink {
                            LinkedSearch(author: authors[index])
                        } label: {
                            HStack(alignment: .firstTextBaseline, spacing: 12) {
                                Text(String(index + 1)).monospacedDigit()
                                    .foregroundStyle(.secondary).font(.footnote)
                                    .frame(minWidth: 17, alignment: .trailing)
                                Text(verbatim: authors[index]).fontWeight(hits.contains(index) ? .semibold : .regular)
                            }
                        }
                        .accessibilityIdentifier("author-" + String(index))
                        .contextMenu {
                            Button("复制姓名", systemImage: "doc.on.doc") { UIPasteboard.general.string = authors[index] }
                        }
                    }
                } header: {
                    Text(verbatim: paper.title).textCase(nil).lineLimit(3)
                } footer: {
                    Text("按原文署名顺序列出。点按姓名，查找目录中匹配这一署名的论文。")
                }
            }
        }
        .navigationTitle("作者 · \(paper.authors.count)")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(.hidden, for: .tabBar)
        .searchable(text: $text, placement: .navigationBarDrawer(displayMode: authors.count > 7 ? .always : .automatic),
                    prompt: "在本文作者中查找")
        .textInputAutocapitalization(.never).autocorrectionDisabled()
    }
}
