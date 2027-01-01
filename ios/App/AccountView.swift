import SwiftUI
import PapersCore

struct AccountView: View {
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    let replace: (Workspace) -> Void
    @State private var email = ""
    @State private var code = ""
    @State private var name = ""
    @State private var sent = false
    @State private var pending = false
    @State private var message: String?
    @State private var confirmLogout = false
    @State private var confirmImport = false
    @State private var importReport: String?
    @State private var importProgress: String?
    @State private var clearHistory = false
    @State private var login = Cloud()

    var body: some View {
        NavigationStack {
            Form {
                if let user = workspace.account {
                    Section {
                        LabeledContent("邮箱", value: user.email)
                        HStack {
                            TextField("昵称", text: $name)
                            Button("保存") { run { try await rename() } }
                                .disabled(name == user.name || name.utf16.count > 80 || !workspace.online)
                        }
                        LabeledContent("同步", value: workspace.syncLabel)
                        Button("立即同步", systemImage: "arrow.triangle.2.circlepath") {
                            run { await workspace.sync(reviewed: true) }
                        }
                            .disabled(workspace.syncing || !workspace.online)
                        Toggle("默认长期保留云端 PDF", isOn: Binding(get: { user.preferences.retain ?? false }, set: { value in
                            run { try await retain(user.changingRetention(to: value)) }
                        }))
                        .disabled(!workspace.online || workspace.syncing)
                        Button("导入本机未登录时的资料") { confirmImport = true }
                            .disabled(!workspace.online || workspace.lastSync == nil || workspace.syncRequiresReview)
                        if let importReport { Text(importReport).font(.callout).foregroundStyle(.secondary) }
                    } header: {
                        Text("AI Conference Papers")
                    } footer: {
                        Text("同一邮箱与网页版共享书库、模型和翻译。退出后保留隔离的本机书库，重新登录原账号可继续同步。")
                    }
                    .onAppear { name = user.name }
                    if !workspace.data.conflicts.isEmpty { conflicts }
                }
                if workspace.account == nil || workspace.expired { signIn }
                if let message { Text(message).foregroundStyle(.red).textSelection(.enabled) }
                Section {
                    Toggle("记录阅读历史与进度", isOn: Binding(get: { workspace.tracking }, set: { workspace.setHistory($0) }))
                    Button("清除阅读与检索历史", role: .destructive) { clearHistory = true }
                    NavigationLink { BackupView() } label: {
                        Label("备份与恢复", systemImage: "externaldrive")
                    }.accessibilityIdentifier("backup")
                } footer: {
                    Text("关闭后不再写入新的位置。原有笔记、收藏和阅读记录会保留。")
                }
                Section("数据与储存") {
                    NavigationLink { CatalogDataView() } label: {
                        LabeledContent("论文数据", value: workspace.downloads.label)
                    }.accessibilityIdentifier("catalogData")
                    NavigationLink { LocalCheck() } label: {
                        LabeledContent("安装与离线检查", value: Installation.version)
                    }.accessibilityIdentifier("localCheck")
                    if let notices = Bundle.main.url(forResource: "NOTICES", withExtension: "txt") {
                        NavigationLink("开源许可") {
                            ScrollView {
                                Text(verbatim: (try? String(contentsOf: notices, encoding: .utf8)) ?? "")
                                    .font(.footnote).textSelection(.enabled).padding()
                            }.navigationTitle("开源许可").navigationBarTitleDisplayMode(.inline)
                        }
                    }
                }
                if workspace.account != nil {
                    Button("退出登录", role: .destructive) { confirmLogout = true }
                }
            }
            .navigationTitle("账号与设置").navigationBarTitleDisplayMode(.inline)
            .disabled(pending)
            .overlay {
                if pending {
                    ProgressView(importProgress ?? "处理中").padding()
                        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
                }
            }
            .interactiveDismissDisabled(pending)
            .toolbar { Button("完成") { dismiss() }.disabled(pending) }
            .confirmationDialog("清除阅读与检索历史？", isPresented: $clearHistory, titleVisibility: .visible) {
                Button("清除历史", role: .destructive) { run { try await workspace.clearHistory() } }
            } message: { Text("这会清除历史和阅读位置，并同步至同一账号。收藏、笔记、已读标记、置顶检索和文件会保留。") }
            .confirmationDialog("退出登录？", isPresented: $confirmLogout, titleVisibility: .visible) {
                Button("退出此设备", role: .destructive) { run { try await logout() } }
            } message: {
                Text("本机有 \(workspace.data.pending) 项待同步。退出后不会再自动上传。")
            }
            .confirmationDialog("仅复制账号中不存在的记录？", isPresented: $confirmImport, titleVisibility: .visible) {
                Button("仅导入书库记录") { importLocal(files: false) }
                Button("导入书库并复制离线 PDF") { importLocal(files: true) }
            } message: {
                Text("收藏、标签、笔记、摘要译文与历史将同步到 \(workspace.account?.email ?? "当前账号")。PDF 文件只复制到当前账号的本机目录。原件会保留。")
            }
        }
    }

    private var signIn: some View {
        Section {
            TextField("邮箱", text: $email)
                .keyboardType(.emailAddress).textContentType(.emailAddress)
                .autocorrectionDisabled().textInputAutocapitalization(.never).disabled(sent)
            if sent {
                TextField("六位验证码", text: $code).keyboardType(.numberPad).textContentType(.oneTimeCode)
                Button("验证并登录") { run { try await connect() } }.disabled(code.count != 6)
                Button("更换邮箱或重新发送") { code = ""; sent = false }
            } else {
                Button("发送验证码") {
                    run {
                        email = email.trimmingCharacters(in: .whitespacesAndNewlines)
                        try await login.sendCode(email: email)
                        sent = true
                    }
                }.disabled(!email.contains("@"))
            }
        } header: {
            Text(workspace.expired ? "重新验证邮箱" : "登录或注册")
        } footer: {
            Text("可直接使用网页版邮箱。未登录时的资料只留在本机，登录后可选择导入。")
        }
        .onAppear { if let account = workspace.account { email = account.email } }
    }

    private var conflicts: some View {
        Section("需要核对的修改") {
            ForEach(workspace.data.conflicts) { item in
                NavigationLink { ConflictView(item: item) } label: {
                    Text(verbatim: item.label).lineLimit(3)
                }
            }
        }
    }

    private func run(_ work: @escaping @MainActor () async throws -> Void) {
        guard !pending else { return }
        message = nil
        pending = true
        Task {
            defer { pending = false }
            do { try await work() }
            catch { message = error.localizedDescription }
        }
    }

    private func importLocal(files: Bool) {
        run {
            importReport = nil
            defer { importProgress = nil }
            let report = try await workspace.importDeviceOnly(includingPDFs: files) { n, total in
                importProgress = "核对 PDF  \(n) / \(total)"
            }
            importReport = "已新增 \(report.records) 条书库记录。" + (files ? "已复制 \(report.files) 项离线 PDF。" : "")
            if !report.failed.isEmpty {
                message = "\(report.failed.count) 项 PDF 未能复制。请检查本机文件和剩余空间，再次导入会跳过已完成的文件。\n" +
                    report.failed.prefix(3).joined(separator: "\n")
            }
        }
    }

    private func connect() async throws {
        let account = try await login.verify(email: email, code: code)
        code = ""
        let next = try await Workspace(downloads: workspace.downloads, cloud: login, account: account)
        try await login.activate(account)
        await workspace.cloud.invalidate()
        replace(next)
    }

    private func retain(_ change: Account.RetentionChange) async throws {
        do {
            let account: Account = try await workspace.cloud.post(.account, "preferences", change)
            try await workspace.accept(account)
        } catch {
            await workspace.sync()
            throw error
        }
    }

    private func rename() async throws {
        let account: Account = try await workspace.cloud.post(.account, "profile", ["name": name])
        try await workspace.accept(account)
        name = account.name
    }

    private func logout() async throws {
        let guest = Cloud()
        let next = try await Workspace(downloads: workspace.downloads, cloud: guest, account: nil)
        try await workspace.cloud.logout()
        replace(next)
    }
}

private extension LibraryConflict {
    var label: String {
        switch local ?? remote {
        case .paper(let entry): entry.card.title
        case .query(let saved): saved.query.title
        case .translation(let item): item.title
        case nil: key
        }
    }

    var canCombine: Bool {
        guard case .paper(let mine) = local, case .paper(let theirs) = remote else { return false }
        return !mine.note.isEmpty && !theirs.note.isEmpty && mine.note != theirs.note &&
            mine.note.utf16.count + theirs.note.utf16.count + 2 <= 64000
    }
}

private struct ConflictView: View {
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    let item: LibraryConflict
    @State private var error: String?
    @State private var choosing = false

    private var current: LibraryValue? {
        switch item.table {
        case "papers": workspace.data.entries[item.key].map(LibraryValue.paper)
        case "queries": workspace.data.queries.first { $0.id == item.key }.map(LibraryValue.query)
        case "translations": workspace.data.translations.first { $0.key == item.key }.map(LibraryValue.translation)
        default: nil
        }
    }

    private func describe(_ value: LibraryValue?) -> String {
        switch value {
        case .paper(let entry): entry.card.title + "\n\n" + (entry.note.isEmpty ? "空笔记" : entry.note)
        case .translation(let t): t.title + "\n\n" + t.abstract
        case .query(let q): q.query.title
        case nil: "已删除"
        }
    }
    var body: some View {
        List {
            Section("本机修改") { Text(verbatim: describe(item.local)) }
            Section("冲突时的云端版本") { Text(verbatim: describe(item.remote)) }
            if stale {
                Section("书库随后又有修改") {
                    Text(verbatim: describe(current))
                    Text("请先复制需要保留的内容。").font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
            if let error { Text(error).foregroundStyle(.red) }
            Section {
                if !stale && item.canCombine {
                    Button("把本机笔记接在云端笔记后") { resolve(.combineNotes) }
                }
                if !stale {
                    if item.local == nil {
                        Button("确认删除记录", role: .destructive) { resolve(.useLocal) }
                    } else {
                        Button("采用本机修改") { resolve(.useLocal) }
                    }
                }
                Button("保留当前书库内容") { resolve(.keepCurrent) }
            }.disabled(choosing)
        }
        .textSelection(.enabled)
        .navigationTitle("对照修改").navigationBarTitleDisplayMode(.inline)
    }
    private var stale: Bool {
        if case .paper = item.local, case .paper(let then) = item.remote, case .paper(let now) = current {
            return then.note != now.note
        }
        return current != item.remote
    }
    private func resolve(_ action: LibraryStore.Resolution) {
        guard !choosing else { return }
        choosing = true
        Task {
            defer { choosing = false }
            do {
                try await workspace.store.resolve(item, choosing: action)
                try await workspace.changed()
                dismiss()
            } catch LibraryError.conflict {
                try? await workspace.reload()
                if !workspace.data.conflicts.contains(item) { dismiss() }
                else { error = "书库记录已更新，请重新核对。" }
            } catch { self.error = error.localizedDescription }
        }
    }
}
