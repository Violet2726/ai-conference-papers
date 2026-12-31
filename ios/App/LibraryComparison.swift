import SwiftUI
import PapersCore

private extension LibraryCheck.Category {
    var label: String {
        switch self {
        case .bookmarks: "收藏与标签"
        case .notes: "笔记与摘录"
        case .read: "已读论文"
        case .searches: "置顶检索"
        case .translations: "摘要译文"
        case .positions: "阅读位置"
        case .files: "PDF 与论文关联"
        }
    }
}

struct LibraryComparison: View {
    @Environment(Workspace.self) private var workspace
    let current: LibraryCheck?
    @State private var previous: LibraryCheck?
    @State private var ready = false
    @State private var failure: String?
    @State private var replacing = false
    @State private var removing = false

    var body: some View {
        Section {
            if let previous {
                if let current, current != previous {
                    if previous.sections == current.sections {
                        Label("核对的资料与基准一致", systemImage: "equal.circle.fill")
                            .foregroundStyle(.green)
                            .accessibilityIdentifier("comparisonMatches")
                    } else {
                        ForEach(current.sections) { row in
                            if let prior = previous.section(row.id), prior != row {
                                LabeledContent(row.id.label) {
                                    if prior.count == row.count { Text("内容有变化") }
                                    else { Text("\(prior.count) → \(row.count) 项") }
                                }
                                .foregroundStyle(.orange)
                            }
                        }
                    }
                } else if current != nil {
                    Label("已保存本次检查", systemImage: "checkmark.circle")
                        .accessibilityIdentifier("comparisonSaved")
                } else {
                    Text("运行上方检查后可比较资料。").foregroundStyle(.secondary)
                }
                LabeledContent("基准版本", value: previous.version)
                LabeledContent("基准时间", value: previous.date.formatted())
            }
            if let current, previous != current {
                Button(previous == nil ? "记住本次检查" : "更新核对基准") {
                    if previous == nil { save(current) } else { replacing = true }
                }
                .accessibilityIdentifier("rememberCheck")
                .disabled(!ready)
            }
            if previous != nil {
                Button("移除核对基准", role: .destructive) { removing = true }.disabled(!ready)
            }
            if let failure { Text(failure).foregroundStyle(.red) }
        } header: {
            Text("更新与续签前后核对")
        } footer: {
            Text("更新前检查并保存基准，更新后在同一书库重新检查。按收藏与标签、笔记、已读、置顶检索、摘要译文、阅读位置和 PDF 分别核对。阅读、编辑和同步也会引起变化。基准只在此书库保存数量和校验值，不能恢复内容，请另行备份。")
        }
        .task {
            guard !ready else { return }
            do { previous = try await workspace.store.comparison() }
            catch { failure = error.localizedDescription }
            ready = true
        }
        .confirmationDialog("替换上次保存的核对基准？", isPresented: $replacing, titleVisibility: .visible) {
            Button("替换", role: .destructive) { if let current { save(current) } }
        }
        .confirmationDialog("移除核对基准？", isPresented: $removing, titleVisibility: .visible) {
            Button("移除基准", role: .destructive) { save(nil) }
        } message: { Text("已保存的论文、笔记和文件会保留。") }
    }

    private func save(_ value: LibraryCheck?) {
        guard ready else { return }
        ready = false
        failure = nil
        Task {
            defer { ready = true }
            do {
                try await workspace.store.saveComparison(value)
                previous = value
            } catch { failure = error.localizedDescription }
        }
    }
}
