import SwiftUI
import PapersCore

struct PaperView: View {
    let card: Paper
    let catalog: Catalog
    var origin: Query? = nil
    var matches: SearchEvidence? = nil
    @Environment(Workspace.self) private var workspace
    @State private var notes = false
    @State private var references = false
    @State private var added = false
    @State private var details: Paper?
    @State private var failure: String?
    @State private var evidence = false
    @State private var draft: TranslationDraft?
    @State private var scroll = ScrollPosition()
    @State private var reading = ArticleScroll()
    @Environment(\.scenePhase) private var phase

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                let current = details ?? card
                let publication = [current.track, current.presentation].compactMap { $0 }.joined(separator: "  ·  ")
                if !publication.isEmpty {
                    Text(verbatim: publication).font(.subheadline.weight(.medium)).foregroundStyle(.tint)
                }
                Text(verbatim: current.title).font(.title2.bold()).textSelection(.enabled)
                    .accessibilityAddTraits(.isHeader).accessibilityIdentifier("paperTitle")
                AuthorLink(paper: current, matches: matches?.matches ?? [])
                if let details {
                    if details.inactive {
                        Label("此论文已撤回，请核实出版记录。", systemImage: "exclamationmark.triangle").foregroundStyle(.red)
                    }
                    PaperDocuments(paper: details)
                    Divider()
                    AbstractView(paper: details, matches: matches, added: $added)
                        .onGeometryChange(for: CGRect.self) { $0.frame(in: .named("paperContent")) } action: { frame in
                            reading.restore(.abstract, frame: frame, snapshot: workspace.pin, position: &scroll)
                        }
                    if let credit = details.evidence?.abstract {
                        Button("摘要来源 · " + credit.sourceName) { evidence = true }.font(.subheadline)
                    }
                    if let entry = workspace.data.entries[card.id], !entry.note.isEmpty {
                        Divider()
                        Button { notes = true } label: {
                            VStack(alignment: .leading, spacing: 6) {
                                Label("笔记与摘录", systemImage: "note.text").font(.headline)
                                Text(verbatim: entry.note).lineLimit(5).font(.body).foregroundStyle(Color.primary)
                            }.multilineTextAlignment(.leading)
                        }
                        .onGeometryChange(for: CGRect.self) { $0.frame(in: .named("paperContent")) } action: { frame in
                            reading.restore(.notes, frame: frame, snapshot: workspace.pin, position: &scroll)
                        }
                    }
                    if let topic = details.topic {
                        Divider()
                        NavigationLink {
                            LinkedSearch(topic: topic)
                        } label: {
                            Label(topic.facetLabel, systemImage: "text.magnifyingglass")
                                .multilineTextAlignment(.leading).font(.subheadline)
                        }
                        .accessibilityHint("查找同主题的论文")
                        .accessibilityIdentifier("browseTopic")
                    }
                } else if let failure {
                    Text(failure).foregroundStyle(.red)
                } else { ProgressView() }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 20).padding(.vertical)
            .coordinateSpace(name: "paperContent")
            .onGeometryChange(for: CGSize.self, of: { $0.size }) { size in
                if details != nil {
                    reading.restore(.page, frame: CGRect(origin: .zero, size: size), snapshot: workspace.pin, position: &scroll)
                }
            }
        }
        .sensoryFeedback(.success, trigger: added) { _, new in new }
        .overlay(alignment: .bottom) {
            if added {
                Label("已添加到笔记", systemImage: "checkmark")
                    .font(.callout.weight(.medium)).padding(.horizontal, 16).padding(.vertical, 10)
                    .background(.regularMaterial, in: .capsule).allowsHitTesting(false)
                    .task {
                        try? await Task.sleep(for: .seconds(1.5))
                        if !Task.isCancelled { added = false }
                    }
            }
        }
        .scrollPosition($scroll)
        .onScrollGeometryChange(for: CGFloat.self) { geometry in
            max(0, geometry.contentOffset.y + geometry.contentInsets.top)
        } action: { _, top in reading.top = top }
        .onScrollPhaseChange { _, next, context in
            if next == .tracking || next == .interacting { reading.begin() }
            if next == .idle {
                reading.top = max(0, context.geometry.contentOffset.y + context.geometry.contentInsets.top)
                reading.flush(card: card, workspace: workspace)
            }
        }
        .onDisappear { reading.flush(card: card, workspace: workspace) }
        .onChange(of: phase) { if phase != .active { reading.flush(card: card, workspace: workspace) } }
        .navigationTitle("\(card.venue) \(String(card.year))")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(.hidden, for: .tabBar)
        .toolbar(.visible, for: .bottomBar)
        .toolbar {
            ToolbarItemGroup(placement: .topBarTrailing) {
                BookmarkButton(card: card)
                if details != nil {
                    Button("来源证据", systemImage: "info.circle") { evidence = true }.accessibilityIdentifier("evidence")
                }
                Menu("更多操作", systemImage: "ellipsis") {
                    ReadButton(card: card)
                    if let details {
                        Button("导出引用", systemImage: "text.quote") { references = true }
                            .accessibilityIdentifier("references")
                        if let citation = try? details.citation {
                            ShareLink(item: citation) { Label("分享书目信息", systemImage: "square.and.arrow.up") }
                        }
                        if let doi = details.doi {
                            Button("复制 DOI", systemImage: "doc.on.doc") { UIPasteboard.general.string = doi }
                        }
                    }
                }
            }
            ToolbarItemGroup(placement: .bottomBar) {
                if let details {
                    Menu("翻译", systemImage: "character.book.closed") {
                        if workspace.online {
                            Button("翻译题名与摘要", systemImage: "text.quote") {
                                draft = TranslationDraft(paper: details, summary: true)
                            }
                            Button("翻译出版方 PDF", systemImage: "doc.richtext") {
                                draft = TranslationDraft(paper: details)
                            }
                            ForEach(workspace.documents.filter { $0.origin.paper == card.id && $0.origin.kind == .original }) { file in
                                Button("翻译本机原文 · " + String(file.digest.prefix(8))) {
                                    draft = TranslationDraft(paper: details, local: file)
                                }
                            }
                        } else {
                            Button("登录后翻译", systemImage: "person.crop.circle") { workspace.presentAccount = true }
                        }
                    }.accessibilityIdentifier("translate")
                    Spacer()
                    ArticleDisplayMenu()
                    Spacer()
                }
                Button("笔记与标签", systemImage: "square.and.pencil") { notes = true }
                    .accessibilityIdentifier("notes")
            }
        }
        .task(id: card.id) {
            if workspace.tracking { reading.pending = workspace.data.entries[card.id]?.position }
            do {
                let current = try await catalog.paper(id: card.id)
                try Task.checkCancellation()
                details = current
                await workspace.visit(current, from: origin)
            } catch CatalogError.missing {
                failure = "当前目录未收录这条书目。仍可查看和编辑已保存的笔记。"
            } catch { if !Task.isCancelled { failure = error.localizedDescription } }
        }
        .sheet(item: $draft) { PrepareTranslation(draft: $0) }
        .sheet(isPresented: $references) { if let details { CitationSheet(papers: [details]) } }
        .sheet(isPresented: $notes) { NoteEditor(card: details ?? card) }
        .sheet(isPresented: $evidence) {
            if let details { EvidenceView(paper: details, snapshot: catalog.info.snapshot, matches: matches?.matches ?? []) }
        }
    }
}

func secure(_ raw: String?) -> URL? {
    guard let raw, let url = URL(string: raw), url.scheme == "https", url.host != nil,
          url.user == nil, url.password == nil else { return nil }
    return url
}

private struct EvidenceView: View {
    let paper: Paper
    let snapshot: String
    let matches: [SearchMatch]
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
                Section("书目") {
                    Text(paper.id).font(.callout.monospaced())
                    LabeledContent("状态", value: paper.publicationStatus)
                    if let doi = paper.doi { Text(doi) }
                    if let date = paper.evidence?.doi_unresolved_on {
                        Label("\(date) 采集时 DOI 未能解析，请核对书目来源。", systemImage: "info.circle")
                            .font(.callout).foregroundStyle(.secondary)
                    }
                    if let url = secure(paper.evidence?.locator) { Link("核对书目", destination: url) }
                    if let url = secure(paper.evidence?.publication) { Link("出版记录", destination: url) }
                    if let observed = paper.evidence?.observed_on { LabeledContent("采集日期", value: observed) }
                    if let date = paper.evidence?.effective_on { LabeledContent("变更日期", value: date) }
                    if let notice = secure(paper.evidence?.notice) { Link("出版方声明", destination: notice) }
                }
                MatchedFields(matches: matches, paper: paper)
                if let credit = paper.evidence?.abstract {
                    Section("摘要") {
                        LabeledContent("来源", value: credit.sourceName)
                        LabeledContent("采集日期", value: credit.observed_on)
                        if let url = secure(credit.locator) { Link("核对原始摘要", destination: url) }
                        if credit.provider == "arxiv" { Text("摘要来自预印本，可能与正式出版稿不同。") }
                    }
                }
                if let missing = paper.evidence?.missing, !missing.isEmpty {
                    Section("未收录的信息") {
                        ForEach(missing.keys.sorted(), id: \.self) { key in
                            LabeledContent(fieldLabel(key), value: missingLabel(missing[key]))
                        }
                    }
                }
                if let url = secure(paper.evidence?.preprint) { Link("相关预印本", destination: url) }
                Section("目录指纹") { Text(snapshot).font(.caption.monospaced()) }
            }
            .textSelection(.enabled)
            .navigationTitle("来源证据").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("完成") { dismiss() }.accessibilityIdentifier("closeEvidence") }
        }
    }
}

private extension Paper {
    var publicationStatus: String {
        switch status {
        case "accepted": "已录用"
        case "published": "已出版"
        case "withdrawn": "已撤回"
        case "retracted": "已撤稿"
        default: status
        }
    }
}

private extension Paper.Evidence.Credit {
    var sourceName: String {
        switch provider {
        case "proceedings": "会议论文集"
        case "archive": "会议存档"
        case "publisher_pdf": "出版方 PDF"
        case "program": "会议日程"
        case "arxiv": "arXiv 预印本"
        case "openreview": "OpenReview"
        case "openalex": "OpenAlex"
        case "semanticscholar": "Semantic Scholar"
        default: provider
        }
    }
}

private func fieldLabel(_ key: String) -> String {
    switch key {
    case "abstract": "摘要"
    case "doi": "DOI"
    case "topic": "主题"
    case "presentation": "展示形式"
    case "pdf_url": "PDF 链接"
    case "openreview_id": "OpenReview ID"
    default: key
    }
}

private func missingLabel(_ code: String?) -> String {
    switch code {
    case "not_provided": "来源未提供"
    case "ambiguous": "归属不明确"
    case "unverified": "未能核实"
    default: code ?? ""
    }
}
