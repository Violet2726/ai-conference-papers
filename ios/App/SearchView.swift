import SwiftUI
import UniformTypeIdentifiers
import PapersCore

private extension Query {
    // Keep matching mode and sort when widening a search. With no
    // search text, clearing the last scope returns to the directory.
    var unfiltered: Query {
        var cleared = Query(q)
        if !q.isEmpty {
            cleared.explore = explore
            cleared.sort = sort
        }
        return cleared
    }
}

struct SearchView: View {
    let search: CatalogSearch
    var linked = false
    private var catalog: Catalog { workspace.catalog }
    @Environment(Workspace.self) private var workspace
    private var query: Query {
        get { search.query }
        nonmutating set { search.replace(newValue, in: catalog) }
    }
    private var resolved: Query { search.page?.query ?? query }
    @State private var filters = false
    @State private var help = false
    @State private var importing = false
    @State private var sharing = false
    @State private var review: ReviewInput?
    @State private var year: Int?
    private var title: String {
        if query.explore { return "主题探索" }
        if linked, !query.author.isEmpty { return "作者检索" }
        if linked, !query.topics.isEmpty { return "主题检索" }
        return "论文检索"
    }

    private var searchText: Binding<String> {
        Binding(get: { query.q }, set: { text in
            guard text != query.q else { return }
            let link = text.trimmingCharacters(in: .whitespacesAndNewlines)
            if SearchLink.recognizes(link) { review = .link(link) }
            else {
                // A multiword insertion can be a whole copied title. No
                // pasteboard access is needed. The core must attest it.
                let phrase = text.count > query.q.count + 1 && text.contains(where: \.isWhitespace)
                var edited = query
                edited.q = text
                search.replace(edited, input: phrase ? .paste : .text, in: catalog)
            }
        })
    }

    private var hasFilters: Bool { query != query.unfiltered }
    private var scopeLabel: String {
        var copy = query
        if !query.q.isEmpty {
            copy.explore = false
            copy.sort = .relevance
        }
        return copy.filters
    }

    var body: some View {
        @Bindable var workspace = workspace
        List {
            if query == Query() {
                directory
            } else {
                if hasFilters {
                    Button {
                        query = resolved.unfiltered
                    } label: {
                        Label(scopeLabel + " · 清除筛选", systemImage: "xmark.circle.fill").font(.subheadline)
                    }
                    .accessibilityIdentifier("clearFilters")
                }
                if let failure = search.failure {
                    ContentUnavailableView {
                        Label("暂时无法完成检索", systemImage: "magnifyingglass")
                    } description: { Text(failure) } actions: {
                        Button("重试") { search.resume(in: catalog) }
                        if canNarrow { Button("仅搜已下载届次") { narrow() } }
                    }
                } else if let page = search.page {
                    results(page)
                } else {
                    ProgressView().frame(maxWidth: .infinity)
                        .accessibilityLabel("正在检索论文")
                        .accessibilityIdentifier("searching")
                }
            }
        }
        .listStyle(.plain)
        .scrollDismissesKeyboard(.interactively)
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(linked ? .inline : .automatic)
        .searchable(text: searchText,
                    placement: linked ? .automatic : .navigationBarDrawer(displayMode: .always),
                    prompt: "关键词、标题、DOI 或链接")
        .searchPresentationToolbarBehavior(.avoidHidingContent)
        .textInputAutocapitalization(.never)
        .autocorrectionDisabled()
        .toolbar {
            if !linked {
                ToolbarItem(placement: .topBarLeading) { AccountButton(presented: $workspace.presentAccount) }
            }
            ToolbarItemGroup(placement: .topBarTrailing) {
                if let page = search.page { PinSearch(query: page.query) }
                Menu("检索操作", systemImage: "ellipsis") {
                    if search.page != nil {
                        Button("分享检索", systemImage: "square.and.arrow.up") { sharing = true }
                            .accessibilityIdentifier("shareSearch")
                    }
                    Button("打开复核文件", systemImage: "doc.badge.magnifyingglass") { importing = true }
                    if canNarrow {
                        Button("仅搜已下载届次", systemImage: "arrow.down.circle") { narrow() }
                    }
                    NavigationLink { CatalogDataView() } label: {
                        Label("论文数据", systemImage: "externaldrive")
                    }
                    Button("检索说明", systemImage: "questionmark.circle") { help = true }
                }.accessibilityIdentifier("searchOptions")
                Button("筛选与排序", systemImage: hasFilters ? "line.3.horizontal.decrease.circle.fill" : "line.3.horizontal.decrease.circle") {
                    filters = true
                }.accessibilityIdentifier("filter")
            }
        }
        .sheet(isPresented: $filters) {
            FilterSheet(query: resolved, info: catalog.info) { query = $0 }
        }
        .sheet(isPresented: $help) { SearchGuide(info: catalog.info) }
        .sheet(isPresented: $sharing) {
            if let page = search.page { ShareSearch(query: page.query, total: page.total, loaded: search.rows) }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.json]) { result in
            switch result {
            case .success(let url): review = .file(url)
            case .failure(let error): workspace.handle(error)
            }
        }
        .sheet(item: $review) { input in
            ReviewSheet(input: input) { query = $0 }
        }
        .onAppear { search.resume(in: catalog) }
        .onDisappear { search.pause() }
        .onSubmit(of: .search) { search.submit(remember) }
    }

    private func remember(_ request: Query) {
        Task {
            do { try await workspace.remember(request) }
            catch { workspace.handle(error) }
        }
    }

    private var canNarrow: Bool {
        let local = workspace.downloads.editions
        return local.count < catalog.info.editions.count && query.restricted(to: local) != nil &&
            (query.editions.isEmpty || !Set(query.editions).isSubset(of: local))
    }

    private func narrow() {
        if let selected = resolved.restricted(to: workspace.downloads.editions) { query = selected }
    }

    @ViewBuilder private var directory: some View {
        let info = catalog.info
        let years = Set(info.editions.map(\.year)).sorted(by: >)
        let selected = year ?? years.first ?? 0
        ContinueReading()
        Section {
            VStack(alignment: .leading, spacing: 12) {
                ViewThatFits(in: .horizontal) {
                    HStack {
                        Text("\(info.records.formatted()) 篇论文").foregroundStyle(.secondary)
                        Spacer()
                        Text(workspace.downloads.label).foregroundStyle(.secondary)
                    }
                    Text("\(info.records.formatted()) 篇 · " + workspace.downloads.label)
                        .foregroundStyle(.secondary)
                }.font(.subheadline)
                Picker("论文年份", selection: Binding(get: { selected }, set: { year = $0 })) {
                    ForEach(years, id: \.self) { Text(String($0)).tag($0) }
                }.pickerStyle(.segmented)
            }.padding(.vertical, 6)
        }.listRowSeparator(.hidden)
        if canNarrow {
            Button { narrow() } label: {
                Label("在已下载的届次内检索", systemImage: "arrow.down.circle")
            }
        }
        let pinned = workspace.data.queries.filter(\.pinned).sorted { $0.at > $1.at }
        if !pinned.isEmpty {
            Section("已置顶") {
                ForEach(pinned.prefix(3)) { row in
                    Button { query = row.query } label: {
                        Label(row.query.title, systemImage: "pin").lineLimit(2)
                    }
                }
                if pinned.count > 3 {
                    NavigationLink("全部已存检索") { SavedSearches { query = $0 } }
                }
            }
        }
        Section {
            ForEach(info.editions.filter { $0.year == selected }) { edition in
                Button {
                    query.editions = [edition.key]
                } label: {
                    HStack(spacing: 12) {
                        Text(edition.venue).font(.headline).foregroundStyle(.primary)
                        if workspace.downloads.editions.contains(edition.key) {
                            Image(systemName: "checkmark.circle").font(.footnote)
                                .foregroundStyle(.secondary).accessibilityLabel("已下载")
                        }
                        Spacer()
                        Text(edition.records.formatted()).monospacedDigit().foregroundStyle(.secondary)
                        Image(systemName: "chevron.right").font(.footnote.bold()).foregroundStyle(.tertiary)
                    }
                    .contentShape(Rectangle())
                    .padding(.vertical, 5)
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("edition-" + edition.key)
            }
        } footer: {
            Text("可在全部届次内检索标题、摘要、作者与主题。会议覆盖以已发布的目录为准。")
        }
    }

    @ViewBuilder private func interpretation(_ page: SearchPage) -> some View {
        // Use the core's terms, including its normalization and vocabulary.
        // Keep long questions out of the sticky results header.
        let question = linked && !page.query.q.isEmpty
        if page.query.explore || !page.expansions.isEmpty || !page.unmatched.isEmpty {
            DisclosureGroup {
                if !page.terms.isEmpty {
                    Text(page.terms.joined(separator: " · ")).textSelection(.enabled)
                }
                if !page.unmatched.isEmpty {
                    Text("未收录 " + page.unmatched.joined(separator: " · ")).foregroundStyle(.secondary)
                }
                ForEach(page.expansions.keys.sorted(), id: \.self) { term in
                    if let alias = page.expansions[term] {
                        Text("\(term) → \(alias)").textSelection(.enabled)
                    }
                }
            } label: {
                VStack(alignment: .leading, spacing: 5) {
                    if question {
                        Text(verbatim: page.query.q).font(.body.weight(.medium))
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if page.query.explore {
                        Text("允许部分匹配 · \(page.terms.count) 个检索词").foregroundStyle(.secondary)
                    } else if !page.expansions.isEmpty {
                        Text("已扩展 \(page.expansions.count) 个缩写")
                    }
                    if !page.unmatched.isEmpty { Text("\(page.unmatched.count) 个词未收录") }
                }
            }
            .font(.subheadline)
            .accessibilityIdentifier("queryInterpretation")
        } else if question {
            Text(verbatim: page.query.q).font(.body.weight(.medium)).textSelection(.enabled)
        }
    }

    @ViewBuilder private func results(_ page: SearchPage) -> some View {
        let rows = search.rows
        interpretation(page)
        if rows.isEmpty {
            ContentUnavailableView(page.outsideScope ? "论文在所选范围之外" : "没有匹配的论文",
                                   systemImage: "doc.text.magnifyingglass",
                                   description: Text(page.query.explore && page.terms.isEmpty
                                       ? "请核对拼写，或试试原文中的英文术语。"
                                       : hasFilters ? "可尝试调整筛选范围。" : "可尝试修改检索词。"))
                .accessibilityIdentifier("noResults")
        } else {
            Section {
                if search.input != nil, page.query.q.hasPrefix("title:\""),
                   page.query.q != query.q.trimmingCharacters(in: .whitespacesAndNewlines) {
                    Button { search.replace(query, in: catalog) } label: {
                        Label("按题名匹配 · 改用原输入检索", systemImage: "arrow.uturn.backward")
                            .font(.subheadline)
                    }.accessibilityIdentifier("literalSearch")
                }
                ForEach(rows) { paper in
                    PaperLink(card: paper, evidence: search.evidence[paper.id], origin: page.query)
                        .accessibilityIdentifier("hit-" + paper.id)
                }
                if rows.count < page.total {
                    if let nextFailure = search.nextFailure {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(nextFailure).font(.callout).foregroundStyle(.secondary)
                            Button("重新加载后续结果") { search.retryNextPage() }
                        }
                    } else {
                        ProgressView().frame(maxWidth: .infinity).id(rows.count).task { await search.nextPage(in: catalog) }
                    }
                }
            } header: {
                VStack(alignment: .leading) {
                    Text("\(page.total.formatted()) 篇 · \(query.sort.label)")
                    if page.abstracts < page.scope && !query.q.isEmpty && !query.with_abstract &&
                        page.evidence.values.first?.matches.first?.field != "identifier" {
                        Text("范围内有 \((page.scope - page.abstracts).formatted()) 篇未收录摘要")
                    }
                    if !query.author.isEmpty {
                        Text("按署名匹配，可能包含同名作者。")
                    }
                }
            }
        }
        if page.total <= 1, !page.outsideScope, let alternative = page.query.topicAlternative {
            NavigationLink { LinkedSearch(query: alternative) } label: {
                Label("按主题探索 · 允许部分关键词匹配", systemImage: "safari")
                    .font(.subheadline)
            }.accessibilityIdentifier("exploreTopic")
        }
    }
}

private struct FilterSheet: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(Workspace.self) private var workspace
    @State var query: Query
    let info: CatalogInfo
    let submit: (Query) -> Void

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("同一位作者的姓名", text: $query.author)
                        .autocorrectionDisabled()
                    Picker("排序", selection: $query.sort) {
                        ForEach(Query.Sort.allCases, id: \.self) { Text($0.label).tag($0) }
                    }
                    Toggle("仅含摘要", isOn: $query.with_abstract)
                    Toggle("包括已撤回论文", isOn: $query.include_inactive)
                    Toggle("扩展学术缩写", isOn: $query.expand)
                    Toggle("探索研究问题", isOn: $query.explore)
                } footer: {
                    Text(query.explore ? "探索允许部分匹配，按关键词覆盖度和相关性排序，查询语法不生效。" : "默认要求每个条件都匹配。多个会议取并集，再与年份取交集。")
                }
                Section("学术分类") {
                    facet("分轨", .tracks, $query.tracks)
                    facet("主题", .topics, $query.topics)
                    facet("报告形式", .presentations, $query.presentations)
                }
                Section {
                    NavigationLink {
                        EditionPicker(info: info, choices: $query.editions)
                    } label: {
                        LabeledContent("指定届次", value: query.editions.isEmpty ? "全部" : "已选 \(query.editions.count) 届")
                    }.accessibilityIdentifier("editionFilter")
                    let saved = workspace.downloads.editions
                    if saved.count < info.editions.count, let local = query.restricted(to: saved),
                       Set(local.editions) != Set(query.editions) {
                        Button("仅搜已下载届次") { query = local }
                    }
                } header: { Text("检索范围") } footer: {
                    if !query.editions.isEmpty {
                        Text("只在指定届次内检索，以下年份和会议筛选仍然生效。")
                    }
                }
                Section("年份") {
                    ForEach(Set(info.editions.map(\.year)).sorted(by: >), id: \.self) { value in
                        option(String(value), value, $query.years)
                    }
                }
                Section("会议") {
                    ForEach(Set(info.editions.map(\.venue)).sorted(), id: \.self) { value in
                        option(value, value.lowercased().replacingOccurrences(of: " ", with: ""), $query.venues)
                    }
                }
                Button("清除全部筛选") { query = query.unfiltered }.disabled(query == query.unfiltered)
            }
            .navigationTitle("筛选与排序").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("应用") { submit(query); dismiss() }.accessibilityIdentifier("apply")
                }
            }
        }
    }

    private func facet(_ title: String, _ axis: Facet, _ values: Binding<[String]>) -> some View {
        NavigationLink {
            FacetPicker(title: title, facet: axis, query: query, choices: values)
        } label: {
            LabeledContent(title, value: values.wrappedValue.isEmpty ? "全部" : "已选 \(values.wrappedValue.count) 项")
        }
    }

    func option<T: Hashable>(_ title: String, _ value: T, _ items: Binding<[T]>) -> some View {
        let checked = items.wrappedValue.contains(value)
        return Button {
            if checked { items.wrappedValue.removeAll { $0 == value } }
            else { items.wrappedValue.append(value) }
        } label: {
            HStack {
                Text(title).foregroundStyle(.primary)
                Spacer()
                if checked { Image(systemName: "checkmark") }
            }
        }
        .accessibilityAddTraits(checked ? .isSelected : [])
    }
}

private struct SearchGuide: View {
    @Environment(\.dismiss) var dismiss
    let info: CatalogInfo
    var body: some View {
        NavigationStack {
            List {
                Section("严格检索") {
                    LabeledContent("连续短语", value: "\"graph neural networks\"")
                    LabeledContent("限定字段", value: "title:retrieval")
                    LabeledContent("任一条件", value: "DPO OR RLHF")
                    LabeledContent("排除词", value: "diffusion -survey")
                    LabeledContent("前缀", value: "contrastiv*")
                }
                Section("定位论文") {
                    Text("可粘贴论文 ID、DOI、OpenReview、arXiv 或收录的出版链接。检索范围不含 PDF 正文。")
                    Text("将网页版检索链接粘贴到搜索栏，或用「检索操作」打开复核文件。核对时按文件中的顺序展示选文。")
                    Text("在筛选中指定作者，姓名中的词必须出现在同一位作者名下。")
                }
                Section("论文目录") {
                    Text(info.release)
                    LabeledContent("摘要", value: info.editions.reduce(0) { $0 + $1.coverage.abstract }.formatted())
                    Text(info.snapshot).font(.caption.monospaced()).textSelection(.enabled)
                }
            }
            .navigationTitle("检索说明").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("完成") { dismiss() } }
        }
    }
}
