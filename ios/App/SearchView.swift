import SwiftUI
import UniformTypeIdentifiers
import PapersCore

struct SearchView: View {
    @Binding var query: Query
    var linked = false
    private var catalog: Catalog { workspace.catalog }
    @Environment(Workspace.self) private var workspace
    @State private var applied: Request?
    @State private var submitted: Request?
    @State private var entry: (query: Query, input: Query.Input)?
    @State private var page: SearchPage?
    @State private var rows = [Paper]()
    @State private var evidence = [String: SearchEvidence]()
    private struct Request: Hashable {
        let query: Query
        let input: Query.Input?
        let attempt: Int
    }
    private var currentRequest: Request {
        Request(query: query, input: entry?.query == query ? entry?.input : nil, attempt: retry)
    }
    private var resolved: Query {
        applied == currentRequest ? page?.query ?? query : query
    }
    @State private var failure: String?
    @State private var retry = 0
    @State private var nextFailure: String?
    @State private var filters = false
    @State private var help = false
    @State private var importing = false
    @State private var sharing = false
    @State private var review: ReviewInput?
    @State private var year: Int?
    private var title: String {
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
                entry = (edited, phrase ? .paste : .text)
                query = edited
            }
        })
    }

    private var hasFilters: Bool {
        var copy = query
        copy.q = ""
        return copy != Query()
    }

    var body: some View {
        @Bindable var workspace = workspace
        let request = currentRequest
        List {
            if query == Query() {
                directory
            } else {
                if hasFilters {
                    Button {
                        query = Query(resolved.q)
                    } label: {
                        Label(scopeLabel + " · 清除筛选", systemImage: "xmark.circle.fill").font(.subheadline)
                    }
                    .accessibilityIdentifier("clearFilters")
                }
                if applied != request {
                    ProgressView().frame(maxWidth: .infinity)
                        .accessibilityLabel("正在检索论文")
                } else if let failure {
                    ContentUnavailableView {
                        Label("暂时无法完成检索", systemImage: "magnifyingglass")
                    } description: { Text(failure) } actions: {
                        Button("重试") { retry += 1 }
                        if canNarrow { Button("仅搜已下载届次") { narrow() } }
                    }
                } else if let page {
                    results(page)
                }
            }
        }
        .listStyle(.plain)
        .scrollDismissesKeyboard(.interactively)
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(linked ? .inline : .automatic)
        .searchable(text: searchText, prompt: "关键词、标题、DOI 或链接")
        .searchPresentationToolbarBehavior(.avoidHidingContent)
        .textInputAutocapitalization(.never)
        .autocorrectionDisabled()
        .toolbar {
            if !linked {
                ToolbarItem(placement: .topBarLeading) { AccountButton(presented: $workspace.presentAccount) }
            }
            ToolbarItemGroup(placement: .topBarTrailing) {
                if applied == request, let page { PinSearch(query: page.query) }
                Menu("检索操作", systemImage: "ellipsis") {
                    if applied == request, page != nil {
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
            if let page { ShareSearch(query: page.query, total: page.total, loaded: rows) }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.json]) { result in
            switch result {
            case .success(let url): review = .file(url)
            case .failure(let error): workspace.handle(error)
            }
        }
        .sheet(item: $review) { input in
            ReviewSheet(input: input) { entry = nil; query = $0 }
        }
        .onChange(of: request) { _, next in
            if submitted != next { submitted = nil }
            if entry?.query != next.query { entry = nil }
        }
        .onSubmit(of: .search) {
            if applied == currentRequest, let page { remember(page.query) }
            else { submitted = currentRequest }
        }
        .task(id: request) { await load(request) }
    }

    // Use exactly the value SwiftUI associated with the task. A live binding
    // can already contain a later keystroke while views are being reconciled.
    // Never clear another request's results on entry to a cancelled task.
    private func load(_ request: Request) async {
        guard !Task.isCancelled, request != applied || failure != nil else { return }
        if request.query == Query() {
            applied = nil
            page = nil
            rows.removeAll()
            evidence.removeAll()
            failure = nil
            nextFailure = nil
            return
        }
        do {
            if !request.query.q.isEmpty { try await Task.sleep(for: .milliseconds(240)) }
            let started = ContinuousClock.now
            let result = try await catalog.search(request.query, limit: SearchPage.firstBatch,
                                                  explaining: true, input: request.input)
            try Task.checkCancellation()
            evidence = result.evidence
            rows = result.items
            page = result
            failure = nil
            if submitted == request {
                submitted = nil
                remember(result.query)
            }
            LocalTiming.report("First results", since: started)
        } catch {
            guard !Task.isCancelled else { return }
            page = nil
            rows.removeAll()
            evidence.removeAll()
            failure = error.localizedDescription
        }
        nextFailure = nil
        applied = request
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

    private var scopeLabel: String { query.filters }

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

    private func nextPage() async {
        guard let page, applied == currentRequest else { return }
        let request = currentRequest, offset = rows.count
        do {
            let next = try await catalog.search(page.query, offset: offset,
                                                limit: SearchPage.nextBatch, explaining: true)
            guard !Task.isCancelled && request == currentRequest && offset == rows.count else { return }
            guard !next.items.isEmpty else { throw CatalogError.integrity }
            evidence.merge(next.evidence) { _, fresh in fresh }
            rows.append(contentsOf: next.items)
        } catch {
            if !Task.isCancelled && request == currentRequest && rows.count == offset { nextFailure = error.localizedDescription }
        }
    }

    @ViewBuilder private func results(_ page: SearchPage) -> some View {
        if rows.isEmpty {
            ContentUnavailableView(page.outsideScope ? "论文在所选范围之外" : "没有匹配的论文",
                                   systemImage: "doc.text.magnifyingglass",
                                   description: Text("可移除筛选，或在筛选中开启探索模式。"))
                .accessibilityIdentifier("noResults")
        } else {
            Section {
                if currentRequest.input != nil, page.query.q.hasPrefix("title:\""),
                   page.query.q != query.q.trimmingCharacters(in: .whitespacesAndNewlines) {
                    Button { entry = nil } label: {
                        Label("按题名匹配 · 改用原输入检索", systemImage: "arrow.uturn.backward")
                            .font(.subheadline)
                    }.accessibilityIdentifier("literalSearch")
                }
                ForEach(rows) { paper in
                    PaperLink(card: paper, evidence: evidence[paper.id], origin: page.query)
                        .accessibilityIdentifier("hit-" + paper.id)
                }
                if rows.count < page.total {
                    if let nextFailure {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(nextFailure).font(.callout).foregroundStyle(.secondary)
                            Button("重新加载后续结果") { self.nextFailure = nil }
                        }
                    } else {
                        ProgressView().frame(maxWidth: .infinity).id(rows.count).task { await nextPage() }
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
                    if !page.unmatched.isEmpty { Text("未匹配 " + page.unmatched.joined(separator: "、")) }
                }
            }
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
                Button("清除全部筛选") { query = Query(query.q) }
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
