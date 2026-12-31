import SwiftUI
import PapersCore

struct TranslationDraft: Identifiable {
    let id = UUID()
    var paper: Paper?
    var upload: Upload?
    var local: PDFFile?
    var summary = false
    var prior: TranslationJob?
    var repairPage: Int?
    var resume = false

    var title: String {
        paper?.title ?? local?.origin.title ?? upload?.label ?? upload?.origin ??
            prior?.file_label ?? prior?.paper ?? "私人 PDF"
    }
}

struct PrepareTranslation: View {
    let draft: TranslationDraft
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    @State private var profile = ""
    @State private var key = ""
    @State private var partial = false
    @State private var first = "1"
    @State private var last = "2"
    @State private var mono = true
    @State private var bilingual = true
    @State private var retain = false
    @State private var rights = false
    @State private var label = ""
    @State private var initial = true
    @State private var busy = false
    @State private var error: String?
    @State private var result: String?
    @State private var requests = ""
    @State private var input = ""
    @State private var output = ""
    @State private var seconds = ""
    @State private var confirmation = false

    private var center: TranslationCenter { workspace.translations }
    private var chosen: CloudModel? { center.models.first { $0.id == profile } }
    private var summary: Bool { draft.summary || draft.prior?.summary == true }
    private var maximum: Int? { draft.upload?.pages ?? draft.local?.pages ?? draft.prior?.source_pages }
    private var heading: String {
        if draft.resume { return "继续翻译" }
        if draft.repairPage != nil { return "重译选定页" }
        return summary ? "翻译摘要" : "翻译 PDF"
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text(verbatim: draft.title).font(.headline)
                    if let maximum { LabeledContent("原文件", value: "\(maximum) 页") }
                    if draft.local != nil || draft.upload != nil {
                        TextField("云端文件标题（可不填）", text: $label)
                    }
                } footer: {
                    if draft.local != nil { Text("提交时上传所选 PDF。文件路径和本机文件名不会作为标题发送。") }
                    else if draft.resume { Text("重用服务器已保存的响应。继续处理和重试可能产生费用。") }
                    else if draft.repairPage != nil { Text("产生独立译稿，保留现有版本。") }
                }

                Section {
                    if !center.models.isEmpty {
                        Picker("模型", selection: $profile) {
                            ForEach(center.models) { item in Text(item.label).tag(item.id) }
                        }.disabled(draft.resume)
                    }
                    if let chosen {
                        Text(verbatim: chosen.model).font(.callout)
                        Text(verbatim: chosen.base_url).font(.footnote.monospaced()).foregroundStyle(.secondary)
                        if !chosen.has_key {
                            SecureField("仅用于此次任务的 API 密钥", text: $key)
                                .textInputAutocapitalization(.never).autocorrectionDisabled()
                        }
                    }
                    NavigationLink(center.models.isEmpty ? "配置模型" : "管理模型") { ModelsView() }
                } header: { Text("简体中文") }

                if !summary { pdfOptions }
                Section {
                    DisclosureGroup("自定义用量上限") {
                        if !summary { budgetField("请求次数", value: $requests) }
                        budgetField("输入词元", value: $input)
                        budgetField("输出词元", value: $output)
                        budgetField("运行秒数", value: $seconds)
                    }
                    Toggle("我有权将原文发送给所选翻译服务", isOn: $rights)
                } footer: {
                    Text("留空沿用服务上限。按模型服务商的价格计费，实际费用取决于原文长度、输出与重试。")
                }
                if let error {
                    Section {
                        Text(error).foregroundStyle(.red)
                        if center.features == nil { Button("重新连接") { Task { await load() } } }
                    }
                }
                if let pending = center.pending.first {
                    Section {
                        Button("核对此前请求的回执") {
                            run { _ = try await center.resolve(pending) }
                        }
                        Text("上一次操作尚未确认，请核对后再提交。").font(.footnote)
                    }
                }
            }
            .disabled(busy || initial)
            .overlay { if busy || initial { ProgressView(busy ? "正在提交" : "正在读取设置") } }
            .interactiveDismissDisabled(busy)
            .navigationTitle(heading).navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() }.disabled(busy) }
                ToolbarItem(placement: .confirmationAction) {
                    Button("提交") { confirmation = true }
                        .disabled(busy || initial || !rights || chosen == nil ||
                                  (chosen?.has_key != true && key.isEmpty) || center.features?.ready != true ||
                                  (!summary && !mono && !bilingual) || !center.pending.isEmpty)
                }
            }
            .confirmationDialog("使用「\(chosen?.label ?? "")」提交任务？", isPresented: $confirmation, titleVisibility: .visible) {
                Button("确认提交") { run { try await submit() } }
            } message: {
                Text(heading + (summary ? "" : partial ? " · 第 \(first)–\(last) 页" : " · 全文") + "，模型调用可能产生费用。")
            }
            .navigationDestination(isPresented: Binding(get: { result != nil }, set: { if !$0 { result = nil } })) {
                if let result {
                    JobView(id: result).navigationBarBackButtonHidden()
                        .toolbar { Button("完成") { dismiss() } }
                }
            }
        }
        .task { if initial { await load() } }
        .onChange(of: center.models) {
            if chosen == nil && !draft.resume { profile = center.models.first?.id ?? "" }
        }
        .onChange(of: chosen) { key = ""; rights = false }
        .onDisappear { key = "" }
    }

    @ViewBuilder private var pdfOptions: some View {
        Section("页码与文件") {
            Toggle("指定页码", isOn: $partial).disabled(draft.resume || draft.repairPage != nil)
            if partial {
                HStack {
                    TextField("起始页", text: $first).keyboardType(.numberPad)
                    Text("至")
                    TextField("结束页", text: $last).keyboardType(.numberPad).multilineTextAlignment(.trailing)
                }.disabled(draft.resume)
            }
            Toggle("译文 PDF", isOn: $mono)
            Toggle("双语对照 PDF", isOn: $bilingual)
            Toggle("长期保留在云端", isOn: $retain)
        }
    }

    private func budgetField(_ title: String, value: Binding<String>) -> some View {
        HStack {
            Text(title)
            TextField("服务上限", text: value).multilineTextAlignment(.trailing).keyboardType(.numberPad)
        }
    }

    private func load() async {
        defer { initial = false }
        do {
            if let user = try await center.refresh() { try await workspace.accept(user) }
            profile = draft.prior?.provider_id ?? center.models.first(where: \.is_default)?.id ?? center.models.first?.id ?? ""
            if chosen == nil && !draft.resume { profile = center.models.first?.id ?? "" }
            let choices = workspace.account?.preferences
            retain = draft.prior?.retain ?? choices?.retain ?? false
            if let prior = draft.prior {
                mono = prior.outputs.contains("monolingual")
                bilingual = prior.outputs.contains("bilingual")
                if case .pages(let start, let end) = prior.pages {
                    first = String(start); last = String(end); partial = true
                }
            } else if let choices, !summary {
                let limit = center.features?.limits.max_pdf_pages ?? Int.max
                let pages = choices.pageSelection(maximum: min(limit, maximum ?? limit))
                mono = choices.outputs.mono
                bilingual = choices.outputs.bilingual
                if case .pages(let start, let end) = pages {
                    first = String(start); last = String(end); partial = true
                } else { last = String(min(maximum ?? 2, 2)) }
            }
            if let page = draft.repairPage { first = String(page); last = first; partial = true }
            if draft.resume, chosen == nil || chosen?.version != draft.prior?.profile_version {
                error = "原模型配置已变更，不能直接续译。请新建任务。"
            } else { error = nil }
        } catch { self.error = error.localizedDescription }
    }

    private func run(_ operation: @escaping @MainActor () async throws -> Void) {
        guard !busy else { return }
        busy = true
        error = nil
        Task {
            defer { busy = false }
            do { try await operation() }
            catch { self.error = error.localizedDescription }
        }
    }

    private func submit() async throws {
        guard let chosen, let features = center.features else { throw TranslationError.model }
        if draft.resume && chosen.version != draft.prior?.profile_version { throw CloudError.service("MODEL_CHANGED") }
        let secret = chosen.has_key ? nil : key
        if let secret, secret.range(of: "^[!-~]{8,8192}$", options: .regularExpression) == nil {
            throw CloudError.service("INVALID_PROVIDER_KEY")
        }
        let caps = features.limits
        func limit(_ raw: String, _ cap: Int) -> Int { raw.isEmpty ? cap : (Int(raw) ?? -1) }
        let budget = ModelBudget(requests: summary ? min(3, caps.requests) : limit(requests, caps.requests),
                                 input: limit(input, caps.input_tokens), output: limit(output, caps.output_tokens),
                                 seconds: limit(seconds, caps.seconds))
        try budget.check(limits: caps, summary: summary)
        var pages = PageSelection.all
        if !summary && partial {
            guard let start = Int(first), let end = Int(last), start > 0, end >= start,
                  end <= min(maximum ?? caps.max_pdf_pages, caps.max_pdf_pages) else { throw TranslationError.pages }
            pages = .pages(start, end)
        }
        let source: TranslationOrder.Source
        let paperID = draft.paper?.id ?? draft.prior?.paper ?? draft.local?.origin.paper
        if let local = draft.local {
            let result = try await center.upload(local, from: workspace.pdfs, consent: rights)
            source = .upload(result, paper: paperID)
        } else if let upload = draft.upload {
            source = .upload(upload, paper: paperID)
        } else if let id = draft.prior?.source.upload_id {
            guard let upload = center.uploads.first(where: { $0.id == id }) else { throw PDFError.unavailable }
            source = .upload(upload, paper: paperID)
        } else if let id = paperID {
            let paper = try await workspace.catalog.paper(id: id)
            source = summary ? .text(paper) : .paper(paper, workspace.pin)
        } else { throw TranslationError.source }
        let order = try TranslationOrder(source: source, profile: chosen, features: features, budget: budget,
                                         consent: rights, pages: pages, translated: mono, bilingual: bilingual)
        let clean = label.trimmingCharacters(in: .whitespacesAndNewlines)
        let request = try TranslationRequest(order: order, profile: chosen, key: secret, keep: retain,
                                             label: clean.isEmpty ? nil : clean, resume: draft.resume ? draft.prior?.id : nil,
                                             repair: draft.repairPage != nil ? draft.prior?.id : nil)
        let job = try await center.submit(request)
        key = ""
        result = job.id
    }
}
