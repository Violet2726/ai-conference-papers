import SwiftUI
import PapersCore

struct ModelsView: View {
    @Environment(Workspace.self) private var workspace
    @State private var editing: CloudModel?
    @State private var adding = false
    @State private var change: ModelChange?
    @State private var busy = false
    @State private var error: String?

    private struct ModelChange {
        let action: String
        let model: CloudModel
        var title: String { action == "clear" ? "清除云端密钥" : "删除模型配置" }
    }

    var body: some View {
        let center = workspace.translations
        List {
            if center.models.isEmpty && !center.refreshing {
                ContentUnavailableView {
                    Label("尚未配置模型", systemImage: "cpu")
                } description: {
                    Text("接入兼容 Chat Completions 的服务。配置将与网页版共享。")
                } actions: {
                    Button("添加模型") { adding = true }.buttonStyle(.borderedProminent)
                }
            }
            ForEach(center.models) { model in
                Button { editing = model } label: {
                    VStack(alignment: .leading, spacing: 5) {
                        HStack {
                            Text(model.label).font(.headline)
                            if model.is_default { Image(systemName: "checkmark.circle.fill").foregroundStyle(.tint).accessibilityLabel("默认") }
                        }
                        Text(verbatim: model.model).font(.subheadline)
                        Text(URL(string: model.base_url)?.host ?? model.base_url).font(.caption.monospaced()).foregroundStyle(.secondary)
                        Label(model.has_key ? "已加密保存在云端" : "提交时提供密钥",
                              systemImage: model.has_key ? "lock" : "key")
                            .font(.footnote).foregroundStyle(.secondary)
                    }.foregroundStyle(.primary).padding(.vertical, 5)
                }
                .swipeActions {
                    Button("删除", systemImage: "trash", role: .destructive) { change = .init(action: "delete", model: model) }
                    if model.has_key {
                        Button("清除密钥", systemImage: "key.slash") { change = .init(action: "clear", model: model) }.tint(.orange)
                    }
                }
                .contextMenu {
                    if !model.is_default {
                        Button("设为默认", systemImage: "checkmark.circle") { update(.init(action: "default", model: model)) }
                    }
                    Button("编辑", systemImage: "pencil") { editing = model }
                    if model.has_key {
                        Button("清除云端密钥", systemImage: "key.slash", role: .destructive) { change = .init(action: "clear", model: model) }
                    }
                    Button("删除模型配置", systemImage: "trash", role: .destructive) { change = .init(action: "delete", model: model) }
                }
            }
            if let error { Text(error).foregroundStyle(.red) }
        }
        .navigationTitle("模型")
        .toolbar { Button("添加模型", systemImage: "plus") { adding = true } }
        .disabled(busy)
        .overlay { if busy || center.refreshing { ProgressView() } }
        .refreshable { do { try await center.refresh() } catch { self.error = error.localizedDescription } }
        .sheet(isPresented: $adding) { ModelEditor(model: nil) }
        .sheet(item: $editing) { ModelEditor(model: $0) }
        .confirmationDialog(change?.title ?? "", isPresented: Binding(get: { change != nil },
            set: { if !$0 { change = nil } }), titleVisibility: .visible, presenting: change) { action in
            Button(action.title, role: .destructive) { update(action) }
        } message: { item in Text("更改「\(item.model.label)」将同步到使用此账号的所有设备。") }
    }

    private func update(_ change: ModelChange) {
        let model = change.model
        struct Request: Encodable, Sendable { let action, id: String; let version: Int }
        busy = true
        Task {
            defer { busy = false }
            do {
                let request = Request(action: change.action, id: model.id, version: model.version)
                let rows: [CloudModel] = try await workspace.cloud.post(.account, "models", request)
                try workspace.translations.updateModels(rows)
                error = nil
            } catch { self.error = error.localizedDescription }
        }
    }
}

private struct ModelEditor: View {
    private struct Profile: Encodable, Sendable {
        let id, model, base_url: String
        let reasoning, legacy_max_tokens, json_mode: Bool
    }
    private struct Update: Encodable, Sendable {
        let id, label: String
        let action = "save"
        let version: Int
        let profile: Profile
        let store, is_default: Bool
        let key: String?
    }
    private struct Probe: Encodable, Sendable {
        let profile: Profile
        let version: Int
        let key: String?
    }
    private struct ProbeResult: Decodable, Sendable { let models: [String]?; let ok: Bool? }
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    let model: CloudModel?
    @State private var id = "m" + UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
    @State private var label = ""
    @State private var base = ""
    @State private var engine = ""
    @State private var key = ""
    @State private var choices = [String]()
    @State private var store = false
    @State private var preferred = false
    @State private var reasoning = false
    @State private var legacy = false
    @State private var json = true
    @State private var busy = false
    @State private var tested = false
    @State private var error: String?
    @State private var confirmsClear = false
    @State private var loaded = false

    private var endpoint: String? { CloudModel.endpoint(base) }
    private var hasPrior: Bool { model?.has_key == true && model?.base_url == endpoint }
    private var version: Int { model?.version ?? 0 }
    private var trimmedLabel: String { label.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var name: String { engine.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var valid: Bool {
        guard let endpoint, !name.isEmpty, name.utf16.count <= 200, !trimmedLabel.isEmpty,
              trimmedLabel.utf16.count <= 100, !store || hasPrior || !key.isEmpty else { return false }
        guard key.isEmpty || (key.range(of: "^[!-~]{8,8192}$", options: .regularExpression) != nil &&
              ![name, endpoint, trimmedLabel].contains(where: { $0.contains(key) })) else { return false }
        return true
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("服务") {
                    TextField("名称", text: $label)
                    TextField("HTTPS 基础地址", text: $base)
                        .keyboardType(.URL).textContentType(.URL).autocorrectionDisabled().textInputAutocapitalization(.never)
                    if !base.isEmpty && endpoint == nil {
                        Text("使用公开域名及 API 根路径，不含模型列表或对话路径。").font(.footnote).foregroundStyle(.red)
                    }
                    HStack {
                        TextField("模型 ID", text: $engine).autocorrectionDisabled().textInputAutocapitalization(.never)
                        if !choices.isEmpty {
                            Menu("已发现的模型", systemImage: "chevron.down.circle") {
                                ForEach(choices, id: \.self) { choice in Button(choice) { engine = choice } }
                            }
                        }
                    }
                }
                Section {
                    SecureField(hasPrior ? "留空沿用原密钥" : "API 密钥", text: $key)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    Toggle("在云端加密保存密钥", isOn: $store)
                    Button("获取可用模型") { probe(list: true) }
                        .disabled(endpoint == nil || (!hasPrior && key.isEmpty))
                    Button(tested ? "连通性测试通过" : "测试模型") { probe(list: false) }
                        .disabled(!valid || (!hasPrior && key.isEmpty))
                } footer: {
                    Text(store ? "密钥由现有云服务加密管理。测试或获取列表时将向所填服务发起请求，可能产生费用。"
                         : "此处的密钥仅供手动测试，不写入配置。每次提交任务时单独提供。")
                }
                if let error { Text(error).foregroundStyle(.red) }
                Section {
                    Toggle("用作默认模型", isOn: $preferred).disabled(model?.is_default == true)
                    DisclosureGroup("服务参数") {
                        Toggle("支持推理强度参数", isOn: $reasoning)
                        Toggle("使用 max_tokens", isOn: $legacy)
                        Toggle("支持 JSON 模式", isOn: $json)
                    }
                }
            }
            .disabled(busy)
            .overlay { if busy { ProgressView() } }
            .interactiveDismissDisabled(busy)
            .navigationTitle(model == nil ? "添加模型" : "编辑模型")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() }.disabled(busy) }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") {
                        if model?.has_key == true && !store { confirmsClear = true }
                        else { save() }
                    }.disabled(busy || !valid)
                }
            }
            .confirmationDialog("保存后会清除此模型的云端密钥", isPresented: $confirmsClear, titleVisibility: .visible) {
                Button("清除密钥并保存", role: .destructive) { save() }
            }
            .onChange(of: base) { previous, next in
                if !previous.isEmpty && CloudModel.endpoint(previous) != CloudModel.endpoint(next) {
                    key = ""
                    choices = []
                }
                tested = false
            }
            .onChange(of: [engine, key, String(json), String(legacy), String(reasoning)]) { tested = false }
            .onAppear {
                guard !loaded else { return }
                loaded = true
                guard let model else { return }
                id = model.id
                base = model.base_url
                engine = model.model
                label = model.label
                preferred = model.is_default
                store = model.has_key
                legacy = model.legacy_max_tokens ?? false
                reasoning = model.reasoning
                json = model.json_mode ?? true
            }
            .onDisappear { key = "" }
        }
    }

    private func profile(_ base: String) -> Profile {
        Profile(id: id, model: name, base_url: base, reasoning: reasoning, legacy_max_tokens: legacy, json_mode: json)
    }

    private func probe(list: Bool) {
        guard let endpoint else { return }
        let body = Probe(profile: profile(endpoint), version: version, key: key.isEmpty ? nil : key)
        busy = true
        error = nil
        Task {
            defer { busy = false }
            do {
                let result: ProbeResult = try await workspace.cloud.post(.translation, list ? "models" : "test", body)
                if list {
                    guard let rows = result.models, !rows.isEmpty else { throw CloudError.service("NO_MODELS") }
                    choices = Array(Set(rows)).sorted()
                    if engine.isEmpty { engine = choices.first ?? "" }
                } else {
                    guard result.ok == true else { throw TranslationError.model }
                    tested = true
                }
            } catch { self.error = error.localizedDescription }
        }
    }

    private func save() {
        guard let endpoint, valid else { return }
        let payload = Update(id: id, label: trimmedLabel, version: version, profile: profile(endpoint),
                             store: store, is_default: preferred, key: store && !key.isEmpty ? key : nil)
        busy = true
        Task {
            defer { busy = false }
            do {
                let result: [CloudModel] = try await workspace.cloud.post(.account, "models", payload)
                try workspace.translations.updateModels(result)
                dismiss()
            } catch { self.error = error.localizedDescription }
        }
    }
}
