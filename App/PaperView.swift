import SwiftUI
import PapersCore

struct PaperView: View {
    let card: Paper
    let catalog: Catalog
    var origin: Query? = nil
    var matches: SearchEvidence? = nil
    @Environment(Workspace.self) private var workspace
    @State private var notes = false
    @State private var details: Paper?
    @State private var failure: String?
    @State private var evidence = false
    @State private var draft: TranslationDraft?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text([card.track, card.presentation].compactMap { $0 }.joined(separator: "  ·  "))
                    .font(.subheadline.weight(.medium)).foregroundStyle(.tint)
                Text(verbatim: card.title).font(.title2.bold()).textSelection(.enabled)
                    .accessibilityAddTraits(.isHeader).accessibilityIdentifier("paperTitle")
                Text(verbatim: card.authors.joined(separator: ", "))
                    .foregroundStyle(.secondary).textSelection(.enabled)
                if let details {
                    if details.inactive {
                        Label("此论文已撤回，请核实出版记录。", systemImage: "exclamationmark.triangle").foregroundStyle(.red)
                    }
                    PaperDocuments(paper: details)
                    if let entry = workspace.data.entries[card.id], !entry.note.isEmpty {
                        Button { notes = true } label: {
                            Label(entry.note, systemImage: "note.text").lineLimit(3).multilineTextAlignment(.leading)
                        }.font(.callout)
                    }
                    Divider()
                    AbstractView(paper: details, matches: matches)
                    if let credit = details.evidence?.abstract {
                        Button("摘要来源 · " + credit.provider) { evidence = true }.font(.subheadline)
                    }
                    if let topic = details.topic {
                        Divider()
                        Text(topic).font(.subheadline).foregroundStyle(.secondary)
                    }
                } else if let failure {
                    Text(failure).foregroundStyle(.red)
                } else { ProgressView() }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 20).padding(.vertical)
        }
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
                        ShareLink(item: details.citation) { Label("分享引用", systemImage: "square.and.arrow.up") }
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
                }
                Button("笔记与标签", systemImage: "square.and.pencil") { notes = true }
                    .accessibilityIdentifier("notes")
            }
        }
        .task(id: card.id) {
            await workspace.visit(card, from: origin)
            do { details = try await catalog.paper(id: card.id) }
            catch { failure = error.localizedDescription }
        }
        .sheet(item: $draft) { PrepareTranslation(draft: $0) }
        .sheet(isPresented: $notes) { NoteEditor(card: card) }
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
                    if let doi = paper.doi { Text(doi) }
                    if let url = secure(paper.evidence?.locator) { Link("核对书目", destination: url) }
                    if let url = secure(paper.evidence?.publication) { Link("出版记录", destination: url) }
                    if let observed = paper.evidence?.observed_on { LabeledContent("采集日期", value: observed) }
                    if let notice = secure(paper.evidence?.notice) { Link("出版方声明", destination: notice) }
                }
                MatchedFields(matches: matches, paper: paper)
                if let credit = paper.evidence?.abstract {
                    Section("摘要") {
                        LabeledContent("来源", value: credit.provider)
                        LabeledContent("采集日期", value: credit.observed_on)
                        if let url = secure(credit.locator) { Link("核对原始摘要", destination: url) }
                        if credit.provider == "arxiv" { Text("摘要来自预印本，可能与正式出版稿不同。") }
                    }
                }
                if let url = secure(paper.evidence?.preprint) { Link("相关预印本", destination: url) }
                Section("目录指纹") { Text(snapshot).font(.caption.monospaced()) }
            }
            .textSelection(.enabled)
            .navigationTitle("来源证据").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("完成") { dismiss() } }
        }
    }
}
