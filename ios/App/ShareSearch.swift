import SwiftUI
import PapersCore

struct ShareSearch: View {
    let query: Query
    let total: Int
    let papers: [Paper]
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    @State private var subset = false
    @State private var selected: Set<String>
    @State private var result: StagedExport?
    @State private var message: String?
    @State private var link: URL?
    @State private var retry = 0

    init(query: Query, total: Int, loaded: [Paper]) {
        self.query = query
        self.total = total
        self.papers = Array(loaded.prefix(5000))
        _selected = State(initialValue: Set(loaded.prefix(5000).map(\.id)))
    }

    var body: some View {
        let ids = subset ? papers.compactMap { selected.contains($0.id) ? $0.id : nil } : nil
        NavigationStack {
            List {
                Section {
                    SearchCriteria(query: query)
                    Picker("复核范围", selection: $subset) {
                        Text("全部结果 · \(total.formatted())").tag(false)
                        Text("指定论文").tag(true)
                    }.disabled(papers.isEmpty)
                    if subset {
                        NavigationLink {
                            ChoosePapers(papers: papers, selected: $selected)
                        } label: {
                            LabeledContent("选择论文", value: "\(selected.count) / \(papers.count)")
                        }
                    }
                } footer: {
                    if subset && total > papers.count {
                        Text("可选取已加载的前 \(papers.count) 篇，顺序与检索结果相同。")
                    }
                }

                Section {
                    if let link {
                        ShareLink(item: link) {
                            Label(subset ? "分享含定位论文的检索链接" : "分享网页检索链接", systemImage: "link")
                        }.accessibilityIdentifier("shareSearchURL")
                    }
                    if let file = result?.urls.first {
                        ShareLink(item: file) {
                            Label("导出复核文件", systemImage: "square.and.arrow.up")
                        }.accessibilityIdentifier("exportReview")
                    } else if let message {
                        Text(message).foregroundStyle(.secondary)
                        Button("重新准备分享") { retry += 1 }
                    } else if ids?.isEmpty == true {
                        Text("请至少选择一篇论文。").foregroundStyle(.secondary)
                    } else {
                        ProgressView("正在核对目录")
                    }
                } footer: {
                    Text("分享内容包括检索条件、目录指纹和选定的论文 ID。请确认检索词可公开。文件不含私人笔记、标签或译文。")
                }
            }
            .navigationTitle("分享检索")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成") { dismiss() }.accessibilityIdentifier("finishShareSearch")
                }
            }
            .task(id: ids) { await prepare(ids) }
            .id(retry)
            .onDisappear { result?.clear(); result = nil; link = nil }
        }
    }

    private func prepare(_ ids: [String]?) async {
        guard !Task.isCancelled else { return }
        link = nil
        message = nil
        result?.clear()
        result = nil
        guard ids?.isEmpty != true else { return }
        do {
            let catalog = workspace.catalog
            let data = try await catalog.exportReview(query, ids: ids)
            try Task.checkCancellation()
            let staged = try await Task.detached(priority: .userInitiated) {
                try StagedExport.single(data, suffix: "review.json")
            }.value
            guard !Task.isCancelled else { staged.clear(); return }
            if (ids?.count ?? 0) < 2 {
                link = try? SearchLink.url(for: query, snapshot: catalog.info.snapshot, paper: ids?.first)
            }
            result = staged
        } catch {
            if !Task.isCancelled { message = error.localizedDescription }
        }
    }
}
