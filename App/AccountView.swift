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
                        Button("立即同步", systemImage: "arrow.triangle.2.circlepath") { run { await workspace.sync() } }
                            .disabled(workspace.syncing || !workspace.online)
                        if let revision = user.preference_revision {
                            let base = user.preferences?.retain ?? false
                            Toggle("默认长期保留云端 PDF", isOn: Binding(get: { base }, set: { value in
                                run { try await retain(value, base: base, revision: revision) }
                            }))
                            .disabled(!workspace.online || workspace.syncing)
                        }
                        Button("导入本机未登录时的资料") { confirmImport = true }
                            .disabled(!workspace.online || workspace.lastSync == nil)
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
                    LabeledContent("离线目录", value: workspace.catalog.info.release)
                    LabeledContent("应用版本", value: appVersion)
                    Text(Bundle.main.bundleIdentifier ?? "").font(.caption.monospaced()).textSelection(.enabled)
                } footer: {
                    Text("关闭后不再写入新的位置。原有笔记、收藏和阅读记录会保留。")
                }
                if workspace.account != nil {
                    Button("退出登录", role: .destructive) { confirmLogout = true }
                }
            }
            .navigationTitle("账号与设置").navigationBarTitleDisplayMode(.inline)
            .disabled(pending)
            .overlay { if pending { ProgressView().padding().background(.regularMaterial, in: Circle()) } }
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
                Button("导入并同步") { run { await workspace.importDeviceOnly() } }
            } message: { Text("本机匿名书库会保留原件。") }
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
                NavigationLink(item.key) { ConflictView(item: item) }
            }
        }
    }

    private var appVersion: String {
        let info = Bundle.main.infoDictionary
        return (info?["CFBundleShortVersionString"] as? String ?? "") + " (" + (info?["CFBundleVersion"] as? String ?? "") + ")"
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

    private func connect() async throws {
        let account = try await login.verify(email: email, code: code)
        code = ""
        let next = try Workspace(catalog: workspace.catalog, cloud: login, account: account)
        await workspace.cloud.invalidate()
        replace(next)
    }

    private func retain(_ value: Bool, base: Bool, revision: Int) async throws {
        struct Change: Encodable {
            let retain, base: Bool
            let revision: Int
        }
        do {
            let account: Account = try await workspace.cloud.post(.account, "preferences",
                Change(retain: value, base: base, revision: revision))
            try await workspace.cloud.update(account)
            workspace.account = account
        } catch {
            await workspace.sync()
            throw error
        }
    }

    private func rename() async throws {
        let account: Account = try await workspace.cloud.post(.account, "profile", ["name": name])
        try await workspace.cloud.update(account)
        workspace.account = account
        name = account.name
    }

    private func logout() async throws {
        let guest = Cloud()
        let next = try Workspace(catalog: workspace.catalog, cloud: guest, account: nil)
        try await workspace.cloud.logout()
        replace(next)
    }
}

private struct ConflictView: View {
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    let item: LibraryConflict
    @State private var error: String?

    private func describe(_ value: LibraryValue?) -> String {
        switch value {
        case .paper(let entry): entry.card.title + "\n\n" + entry.note
        case .translation(let t): t.title + "\n\n" + t.abstract
        case .query(let q): q.query.q
        case nil: "已删除"
        }
    }
    var body: some View {
        List {
            Section("本机修改") { Text(verbatim: describe(item.local)) }
            Section("冲突时的云端版本") { Text(verbatim: describe(item.remote)) }
            if let error { Text(error).foregroundStyle(.red) }
            Section {
                Button("采用本机修改") { resolve(true) }
                Button("保留当前书库内容") { resolve(false) }
            }
        }
        .textSelection(.enabled)
        .navigationTitle("对照修改").navigationBarTitleDisplayMode(.inline)
    }
    private func resolve(_ keep: Bool) {
        Task {
            do {
                try await workspace.store.resolve(item, keepLocal: keep)
                try await workspace.changed()
                dismiss()
            } catch { self.error = error.localizedDescription }
        }
    }
}
