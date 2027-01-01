import SwiftUI
import PapersCore

enum ReviewInput: Identifiable, Hashable {
    case file(URL)
    case link(String)
    var id: Self { self }

    func read(snapshot: String) throws -> Review {
        switch self {
        case .file(let url):
            return try Review.read(ImportedFile.read(url, limit: Review.byteLimit))
        case .link(let address):
            return try SearchLink(address).document(on: snapshot)
        }
    }
}

struct ReviewSheet: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(Workspace.self) private var workspace
    let input: ReviewInput
    let use: (Query) -> Void
    @State private var document: Review?
    @State private var report: ReviewReport?
    @State private var rows = [Paper]()
    @State private var evidence = [String: SearchEvidence]()
    @State private var failure: (any Error)?

    var body: some View {
        NavigationStack {
            List {
                if let document { conditions(document) }
                if let report {
                    summary(report)
                    results(report)
                }
                if let failure {
                    Section {
                        Label(failure.localizedDescription, systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.secondary).textSelection(.enabled)
                        if failure is CatalogDeliveryError || failure is URLError {
                            Button(rows.isEmpty ? "重试" : "重新加载后续结果") { self.failure = nil }
                        }
                    }
                } else if report == nil {
                    ProgressView("正在本机核对").frame(maxWidth: .infinity)
                }
            }
            .navigationTitle("检索复核")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭", systemImage: "xmark") { dismiss() }
                }
            }
            .task(id: failure == nil) {
                guard report == nil, failure == nil else { return }
                do {
                    // A retry must check the file the user opened, even if
                    // the document provider has since changed it or gone away.
                    let file: Review
                    if let document { file = document }
                    else {
                        let snapshot = workspace.pin, source = input
                        file = try await Task.detached(priority: .userInitiated) {
                            try source.read(snapshot: snapshot)
                        }.value
                        try Task.checkCancellation()
                        document = file
                    }
                    let checked = try await workspace.catalog.review(file)
                    try Task.checkCancellation()
                    report = checked
                } catch { if !Task.isCancelled { failure = error } }
            }
        }
    }

    private func conditions(_ file: Review) -> some View {
        Section {
            SearchCriteria(query: file.query)
            if let reason = file.reason, !reason.isEmpty {
                Text(verbatim: reason).font(.callout).textSelection(.enabled)
            }
            DisclosureGroup("目录指纹") {
                Text(verbatim: file.snapshot).font(.caption.monospaced()).textSelection(.enabled)
                if case .file = input { LabeledContent("文件创建于", value: file.created.formatted()) }
            }
            if file.query != Query(), report != nil || file.snapshot != workspace.pin {
                Button(file.snapshot == workspace.pin ? "打开完整检索" : "用当前目录重新检索",
                       systemImage: "magnifyingglass") {
                    use(file.query)
                    dismiss()
                }.accessibilityIdentifier("useReviewedQuery")
            }
        } footer: {
            Text("只在本机核对。打开复核文件不会自动收藏、上传或更改笔记。")
        }
    }

    @ViewBuilder private func summary(_ result: ReviewReport) -> some View {
        Section {
            LabeledContent("检索结果", value: result.total.formatted())
            if let selected = result.document.ids {
                LabeledContent("符合条件的选文", value: "\(result.matched.count) / \(selected.count)")
                issues("重复 ID", result.duplicate)
                issues("目录未收录", result.missing)
                issues("不在检索结果中", result.outside)
            }
        } header: {
            if case .link(let value) = input, (try? SearchLink(value).snapshot) == nil {
                Text("链接未指定版本，按当前目录检索")
            } else {
                Label("目录指纹一致", systemImage: "checkmark.circle")
            }
        }
    }

    @ViewBuilder private func issues(_ title: String, _ ids: [String]) -> some View {
        if !ids.isEmpty {
            DisclosureGroup("\(title) · \(ids.count)") {
                Text(verbatim: ids.joined(separator: "\n")).font(.footnote.monospaced()).textSelection(.enabled)
            }
        }
    }

    private func results(_ result: ReviewReport) -> some View {
        let subset = result.document.ids != nil
        let count = subset ? result.matched.count : result.total
        return Section(subset ? "按文件中的选文顺序" : "按检索顺序") {
            ForEach(rows) { paper in
                PaperLink(card: paper, evidence: evidence[paper.id], origin: document?.query)
                    .accessibilityIdentifier("reviewed-" + paper.id)
            }
            if count == 0 {
                Text("没有符合条件的论文。").foregroundStyle(.secondary)
            } else if rows.count < count && failure == nil {
                ProgressView().frame(maxWidth: .infinity)
                    .id(rows.count)
                    .task {
                        let offset = rows.count
                        do {
                            let limit = offset == 0 ? SearchPage.firstBatch : SearchPage.nextBatch
                            let page = try await workspace.catalog.selection(in: result, offset: offset, limit: limit)
                            guard !Task.isCancelled, offset == rows.count else { return }
                            guard !page.items.isEmpty else { throw CatalogError.integrity }
                            evidence.merge(page.evidence) { _, current in current }
                            rows.append(contentsOf: page.items)
                        } catch { if !Task.isCancelled, offset == rows.count { failure = error } }
                    }
            }
        }
    }
}

struct SearchCriteria: View {
    let query: Query

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(verbatim: query.title.isEmpty ? "全部论文" : query.title).font(.headline)
            if !query.q.isEmpty && !query.filters.isEmpty {
                Text(verbatim: query.filters).font(.subheadline).foregroundStyle(.secondary)
            }
        }.textSelection(.enabled).padding(.vertical, 4)
    }
}
