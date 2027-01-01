import SwiftUI
import PapersCore

struct TranslationsView: View {
    @Environment(Workspace.self) private var workspace
    @Environment(\.scenePhase) private var phase
    @Binding var account: Bool
    @State private var draft: TranslationDraft?
    @State private var message: String?
    private var center: TranslationCenter { workspace.translations }

    var body: some View {
        NavigationStack {
            List {
                if workspace.online {
                    if let alert = center.alert {
                        Section {
                            Text(alert).foregroundStyle(.secondary)
                            Button("重试") { Task { await refresh() } }
                        }
                    }
                    if !center.pending.isEmpty {
                        Section("待确认的回执") {
                            ForEach(center.pending) { op in
                                Button {
                                    Task {
                                        do {
                                            let reply = try await center.resolve(op)
                                            switch reply.state {
                                            case "accepted": message = "已找到原请求，结果已更新。"
                                            case "removed": message = "原任务或文件已移除。"
                                            default: message = "服务器未受理此请求，可以重新提交。"
                                            }
                                        } catch { message = error.localizedDescription }
                                    }
                                } label: {
                                    Label("核对" + (op.kind == "translation" ? "翻译" : "上传") + " · " +
                                          op.created.formatted(date: .abbreviated, time: .shortened), systemImage: "arrow.clockwise")
                                }.disabled(center.working)
                            }
                        }
                    }
                    if !center.current.isEmpty {
                        Section("进行中") {
                            ForEach(center.current) { item in job(item) }
                        }
                    }
                    Section {
                        NavigationLink { ModelsView() } label: {
                            Label("模型", systemImage: "cpu").badge(center.models.count)
                        }
                        NavigationLink { UploadsView() } label: {
                            Label("云端原文", systemImage: "icloud").badge(center.uploads.count)
                        }
                        NavigationLink { DownloadsView() } label: {
                            Label("离线 PDF", systemImage: "arrow.down.doc").badge(workspace.documents.count)
                        }
                    }
                    if center.jobs.isEmpty && !center.refreshing && center.alert == nil {
                        ContentUnavailableView {
                            Label("还没有翻译任务", systemImage: "character.book.closed")
                        } description: {
                            Text("从论文详情翻译标题、摘要或全文，也可以选择已下载的 PDF。")
                        }
                    }
                    if !center.history.isEmpty {
                        Section("历史任务") {
                            ForEach(center.history) { item in job(item) }
                            if center.more {
                                Button("加载更早的任务") {
                                    Task {
                                        do { try await center.earlier() }
                                        catch { message = error.localizedDescription }
                                    }
                                }.disabled(center.working)
                            }
                        }
                    }
                } else {
                    ContentUnavailableView {
                        Label("翻译与云端原文", systemImage: "character.book.closed")
                    } description: {
                        Text("登录网页版使用的账号，即可使用已有模型，查看任务和译稿。")
                    } actions: {
                        Button(workspace.expired ? "重新登录" : "登录") { account = true }
                            .buttonStyle(.borderedProminent)
                    }.listRowBackground(Color.clear)
                    NavigationLink { DownloadsView() } label: { Label("离线 PDF", systemImage: "arrow.down.doc") }
                }
                if !workspace.data.translations.isEmpty {
                    Section("书库中的摘要译文") {
                        ForEach(workspace.data.translations.sorted { $0.created > $1.created }) { item in
                            NavigationLink { StoredTranslationView(item: item) } label: {
                                VStack(alignment: .leading) {
                                    Text(verbatim: item.title).font(.headline).lineLimit(3)
                                    Text(verbatim: item.model).font(.footnote).foregroundStyle(.secondary)
                                }.padding(.vertical, 3)
                            }
                        }
                    }
                }
            }
            .navigationTitle("翻译")
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { AccountButton(presented: $account) }
                if workspace.online {
                    ToolbarItem(placement: .topBarTrailing) {
                        Menu("新建翻译", systemImage: "plus") {
                            Section("使用本机原文") {
                                ForEach(workspace.documents.filter { $0.origin.kind == .original }) { file in
                                    Button(file.origin.title) { draft = TranslationDraft(local: file) }
                                }
                                NavigationLink { DownloadsView() } label: { Label("导入 PDF", systemImage: "folder") }
                            }
                        }
                    }
                }
            }
            .sheet(item: $draft) { PrepareTranslation(draft: $0) }
            .overlay { if center.refreshing && center.updated == nil { ProgressView() } }
            .alert("翻译", isPresented: Binding(get: { message != nil }, set: { if !$0 { message = nil } })) {
                Button("好", role: .cancel) { message = nil }
            } message: { Text(message ?? "") }
            .refreshable { await refresh() }
            .task(id: phase) {
                if phase == .active, workspace.online, center.updated?.timeIntervalSinceNow ?? -.infinity < -5 {
                    await refresh()
                }
            }
        }
    }

    private func job(_ item: TranslationJob) -> some View {
        NavigationLink { JobView(id: item.id) } label: { JobRow(item: item) }
    }
    private func refresh() async {
        await center.poll(workspace)
    }
}

private struct JobRow: View {
    @Environment(Workspace.self) private var workspace
    let item: TranslationJob
    @State private var title: String?
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(item.summary ? "摘要" : "PDF")
                Text(item.statusLabel).foregroundStyle(item.status == .failed ? Color.red : Color.accentColor)
                Spacer()
                if let date = serverDate(item.created_at) { Text(date, style: .date).foregroundStyle(.secondary) }
            }.font(.subheadline)
            Text(verbatim: title ?? item.name).font(.headline).lineLimit(3)
            if item.active { ProgressView(value: item.progress.percent, total: 100) }
            Text(verbatim: item.model).font(.footnote).foregroundStyle(.secondary)
        }
        .padding(.vertical, 5)
        .task(id: item.paper) {
            title = nil
            guard let id = item.paper else { return }
            let name = try? await workspace.catalog.paper(id: id).title
            if !Task.isCancelled { title = name }
        }
    }
}

private struct UploadsView: View {
    @Environment(Workspace.self) private var workspace
    @State private var open: PDFFile?
    @State private var draft: TranslationDraft?
    @State private var removing: Upload?
    @State private var busy = false
    @State private var message: String?

    private var center: TranslationCenter { workspace.translations }
    var body: some View {
        List {
            if center.uploads.isEmpty {
                ContentUnavailableView("暂无云端原文", systemImage: "icloud",
                    description: Text("从本机文件发起翻译后，可在此处管理原文。"))
            }
            ForEach(center.uploads) { file in
                Section {
                    Button {
                        run { open = try await center.original(file, workspace: workspace) }
                    } label: {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(file.label ?? file.origin ?? "PDF · " + String(file.sha256.prefix(12))).font(.headline)
                            Text("\(file.pages) 页 · " + ByteCountFormatter.string(fromByteCount: Int64(file.bytes), countStyle: .file))
                                .font(.subheadline).foregroundStyle(.secondary)
                        }
                    }
                    Button("翻译这份文件", systemImage: "character.book.closed") { draft = TranslationDraft(upload: file) }
                    if file.expires_at != nil {
                        Button("长期保留", systemImage: "icloud") { run { try await center.updateUpload(file, keep: true) } }
                    }
                    Button("移除云端原文", systemImage: "trash", role: .destructive) { removing = file }
                } footer: {
                    if let date = file.expires_at.flatMap(serverDate) { Text("到期时间 " + date.formatted()) }
                    else { Text("长期保留") }
                }
            }
        }
        .navigationTitle("云端原文")
        .overlay { if busy { ProgressView() } }
        .disabled(busy)
        .refreshable { do { try await center.refresh() } catch { message = error.localizedDescription } }
        .fullScreenCover(item: $open) { PDFReader(file: $0) }
        .sheet(item: $draft) { PrepareTranslation(draft: $0) }
        .confirmationDialog("从当前账号移除原文？", isPresented: Binding(get: { removing != nil },
            set: { if !$0 { removing = nil } }), titleVisibility: .visible, presenting: removing) { item in
            Button("从云端移除", role: .destructive) { run { try await center.updateUpload(item, keep: false) } }
        }
        .alert("云端原文", isPresented: Binding(get: { message != nil }, set: { if !$0 { message = nil } })) {
            Button("好", role: .cancel) { message = nil }
        } message: { Text(message ?? "") }
    }

    private func run(_ operation: @escaping @MainActor () async throws -> Void) {
        busy = true
        Task {
            defer { busy = false }
            do { try await operation() }
            catch { message = error.localizedDescription }
        }
    }
}
