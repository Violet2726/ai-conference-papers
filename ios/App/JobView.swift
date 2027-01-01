import SwiftUI
import PapersCore

struct JobView: View {
    let id: String
    @Environment(Workspace.self) private var workspace
    @Environment(\.scenePhase) private var phase
    @Environment(\.dismiss) private var dismiss
    @State private var paper: Paper?
    @State private var open: PDFFile?
    @State private var requested: Int?
    @State private var text: TextArtifact?
    @State private var draft: TranslationDraft?
    @State private var busy = false
    @State private var message: String?
    @State private var cancel = false
    @State private var delete = false
    @State private var preview: PDFKind?
    @State private var unreadable = Set<String>()
    private var center: TranslationCenter { workspace.translations }
    private var item: TranslationJob? { center.job(id) }

    var body: some View {
        List {
            if let item {
                let editions = item.pdfEditions(in: workspace.documents, excluding: unreadable)
                let review = editions.review(preferred: preview)
                summary(item)
                if let message { Section { Text(message).foregroundStyle(.red).textSelection(.enabled) } }
                if item.readable && item.summary {
                    if let text {
                        Section("摘要译文") {
                            Text(verbatim: text.title).font(.headline).textSelection(.enabled)
                            Text(verbatim: text.abstract).lineSpacing(5).textSelection(.enabled)
                            if let bytes = try? item.translationKeyBytes(),
                               !workspace.data.translations.contains(where: { $0.key == fingerprint(bytes) }) {
                                Button("保存到书库", systemImage: "books.vertical") {
                                    run { try await workspace.storeText(text, from: item) }
                                }
                            }
                            ShareLink(item: text.title + "\n\n" + text.abstract) { Label("分享译文", systemImage: "square.and.arrow.up") }
                        }
                    } else {
                        Section { Button("读取译文") { run { try await loadText(item) } } }
                    }
                }
                if !item.summary { files(item, editions, review) }
                if let report = item.quality {
                    QualityReport(report: report, edition: review, locate: { page in
                        if let review { read(review, item, editions.local[review], page) }
                    }, repair: item.readable ? { page in
                        draft = TranslationDraft(prior: item, repairPage: page)
                    } : nil)
                }
                usage(item)
                actions(item)
            } else {
                ContentUnavailableView("任务不可用", systemImage: "doc.badge.ellipsis", description: Text(message ?? "此记录可能已在其他设备上删除。"))
            }
        }
        .navigationTitle(item?.summary == true ? "摘要翻译" : "PDF 翻译")
        .navigationBarTitleDisplayMode(.inline)
        .disabled(busy)
        .overlay { if busy { ProgressView().padding().background(.regularMaterial, in: Circle()) } }
        .refreshable { do { try await center.load(id) } catch { message = error.localizedDescription } }
        .task(id: item?.paper) {
            paper = nil
            guard let id = item?.paper else { return }
            let card = try? await workspace.catalog.paper(id: id)
            if !Task.isCancelled { paper = card }
        }
        .task(id: phase == .active && item?.readable == true) {
            guard phase == .active, workspace.online, let item, item.readable, item.summary, text == nil else { return }
            do { try await loadText(item) }
            catch { if !Task.isCancelled { message = error.localizedDescription } }
        }
        .sheet(item: $draft) { PrepareTranslation(draft: $0) }
        .fullScreenCover(item: $open) { PDFReader(file: $0, requestedPage: requested) }
    }

    @ViewBuilder private func summary(_ job: TranslationJob) -> some View {
        Section {
            if let paper {
                NavigationLink { PaperView(card: paper, catalog: workspace.catalog) } label: {
                    Text(verbatim: paper.title).font(.headline)
                }
            } else { Text(verbatim: job.name).font(.headline) }
            LabeledContent("状态", value: job.statusLabel)
            if job.active {
                ProgressView(value: job.progress.percent, total: 100)
                if let page = job.progress.page { LabeledContent("处理页", value: String(page)) }
                if let start = job.progress.part_first, let end = job.progress.part_last {
                    LabeledContent("分段", value: "\(start)–\(end)")
                }
                if let blocks = job.progress.blocks_done, let total = job.progress.blocks_total {
                    LabeledContent("内容块", value: "\(blocks) / \(total)")
                }
            }
            if let issue = job.error {
                Text(job.failureMessage).foregroundStyle(.red)
                Text([issue.code, issue.stage, issue.http_status.map(String.init)].compactMap { $0 }.joined(separator: " · "))
                    .font(.footnote.monospaced()).textSelection(.enabled)
            }
            LabeledContent("来源", value: job.sourceLabel)
            if let tag = job.preprint_id ?? job.source.arxiv_id { LabeledContent("arXiv", value: tag) }
            if let origin = job.source_origin { Text(verbatim: origin).font(.footnote).textSelection(.enabled) }
            if job.source_match == "unconfirmed" {
                Label("文件与论文的对应关系未确认，不会合并到论文阅读记录。", systemImage: "exclamationmark.triangle")
                    .font(.callout).foregroundStyle(.orange)
            }
            if let end = job.end { LabeledContent("原文页码", value: "\(job.start)–\(end)") }
            if let date = serverDate(job.created_at) { LabeledContent("提交于", value: date.formatted()) }
            if let date = job.expires_at.flatMap(serverDate) { LabeledContent("到期时间", value: date.formatted()) }
            if !job.active && job.artifact_state == .expired {
                Text("云端文件已过期，已下载的副本仍可在本机阅读。").font(.footnote)
            }
        }
    }

    @ViewBuilder private func files(_ job: TranslationJob, _ editions: TranslationJob.PDFEditions,
                                    _ review: PDFKind?) -> some View {
        let kinds = editions.kinds
        if !kinds.isEmpty {
            Section {
                ForEach(kinds, id: \.self) { kind in
                    let local = editions.local[kind]
                    Button { read(kind, job, local) } label: {
                        Label((local == nil ? "下载并打开" : "阅读") + kind.label,
                              systemImage: local == nil ? "arrow.down.doc" : "book")
                    }
                }
                if let review, kinds.contains(.monolingual) && kinds.contains(.bilingual) {
                    Picker("核对时打开", selection: Binding<PDFKind>(get: { review }, set: { preview = $0 })) {
                        Text("译文").tag(PDFKind.monolingual)
                        Text("双语对照").tag(PDFKind.bilingual)
                    }
                }
                if job.readable && job.expires_at != nil {
                    Button("在云端长期保留", systemImage: "icloud") { run { try await center.change(job, action: "keep") } }
                }
            } header: { Text("文件") }
            footer: { Text("下载后可离线阅读。移除云端任务不会自动删除已下载的文件。") }
        }
    }

    @ViewBuilder private func usage(_ job: TranslationJob) -> some View {
        Section("模型与用量") {
            LabeledContent("模型", value: job.model)
            if let version = job.profile_version { LabeledContent("配置版本", value: String(version)) }
            LabeledContent("模型请求", value: job.usage.model_requests.formatted())
            if let total = job.usage.total_tokens { LabeledContent("已报告词元", value: total.formatted()) }
            if let reused = job.usage.reused, reused > 0 { LabeledContent("已重用", value: reused.formatted()) }
            if let retries = job.usage.retries, retries > 0 { LabeledContent("重试", value: retries.formatted()) }
            if job.usage_state != "known" || job.usage.unreported_requests > 0 {
                Label("部分请求未返回用量，合计可能不完整。", systemImage: "info.circle").font(.footnote)
            }
            if let cost = job.usage.estimated_cost_usd {
                LabeledContent("估计费用", value: cost.formatted(.currency(code: "USD").precision(.fractionLength(2...6))))
            }
            if let start = serverDate(job.created_at), let end = job.published_at.flatMap(serverDate) {
                LabeledContent("提交到发布", value: "\(Int(end.timeIntervalSince(start))) 秒")
            }
            DisclosureGroup("核验记录") {
                Text(verbatim: job.id)
                if let engine = job.engine { Text("Services " + engine) }
                Text("SHA-256 " + job.source_sha256)
                if let parent = job.repair_from ?? job.resumed_from { Text("原任务 " + parent) }
            }.font(.caption.monospaced()).textSelection(.enabled)
        }
    }

    @ViewBuilder private func actions(_ job: TranslationJob) -> some View {
        Section {
            if job.active {
                Button("取消任务", role: .destructive) { cancel = true }.disabled(job.status == .cancelling)
                    .confirmationDialog("取消未完成的工作？", isPresented: $cancel, titleVisibility: .visible) {
                        Button("取消任务", role: .destructive) { run { try await center.change(job, action: "cancel") } }
                    } message: { Text("已经发出的模型请求仍可能计费。") }
            } else {
                if job.status == .failed, let responses = job.saved_responses, responses > 0 {
                    Button("继续翻译 · 已有 \(responses) 条响应") { draft = TranslationDraft(prior: job, resume: true) }
                }
                Button("以此配置新建翻译") { draft = TranslationDraft(prior: job) }
                Button("删除云端任务", role: .destructive) { delete = true }
                    .confirmationDialog("删除任务和云端结果？", isPresented: $delete, titleVisibility: .visible) {
                        Button("删除", role: .destructive) {
                            run { try await center.change(job, action: "delete"); dismiss() }
                        }
                    } message: { Text("所有设备都将失去该任务，已保存到书库的内容会保留。") }
            }
        }
    }

    private func loadText(_ job: TranslationJob) async throws {
        text = try await center.text(for: job)
    }

    private func read(_ kind: PDFKind, _ job: TranslationJob, _ local: PDFFile?, _ page: Int? = nil) {
        run {
            let file: PDFFile
            if let local {
                do { try await workspace.pdfs.verify(local) }
                catch {
                    unreadable.insert(local.digest)
                    message = "本机副本未通过完整性检查。可重新下载或从备份恢复。"
                    return
                }
                file = local
            } else {
                file = try await center.download(kind, job: job, workspace: workspace)
                unreadable.remove(file.digest)
            }
            requested = page
            open = file
        }
    }

    private func run(_ operation: @escaping @MainActor () async throws -> Void) {
        guard !busy else { return }
        busy = true
        message = nil
        Task {
            defer { busy = false }
            do { try await operation() }
            catch { message = error.localizedDescription }
        }
    }
}
