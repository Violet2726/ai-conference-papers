import SwiftUI
import PDFKit
import PapersCore

struct PDFReader: View {
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    let file: PDFFile
    var requestedPage: Int?
    var excerpt: PDFExcerpt?
    @State private var session: ReadingSession?
    @State private var failure: String?
    @State private var edition: PDFFile?

    var body: some View {
        NavigationStack {
            Group {
                if let session {
                    ReadingControls(session: session) { edition = $0 }
                        .id(session.file.id)
                        .disabled(edition != nil)
                        .overlay { if edition != nil { ProgressView("切换版本") } }
                } else if let failure {
                    ContentUnavailableView("无法阅读", systemImage: "doc.badge.ellipsis", description: Text(failure))
                } else { ProgressView("打开 PDF") }
            }
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭", systemImage: "xmark") {
                        session?.close()
                        dismiss()
                    }.accessibilityIdentifier("readerClose")
                }
            }
        }
        .task(id: edition?.id) {
            if let edition, let session {
                await open(edition, from: session)
                if !Task.isCancelled { self.edition = nil }
            } else if session == nil { await open(file) }
        }
        .onChange(of: phase) { _, next in if next != .active { session?.save() } }
        .onDisappear { session?.close() }
    }

    private func open(_ next: PDFFile, from previous: ReadingSession? = nil) async {
        do {
            let url = try await workspace.pdfs.open(next)
            var card: Paper?
            var entry: LibraryEntry?
            if let id = next.origin.paper {
                entry = workspace.data.entries[id]
                if let saved = entry?.card { card = saved }
                else { card = try? await workspace.catalog.paper(id: id) }
            }
            var start = next.startPosition(in: entry)
            try Task.checkCancellation()
            var refocus = false
            if let previous {
                guard next.sharesSource(with: previous.file) else { throw PDFError.mapping }
                if let position = previous.location(in: next) {
                    start = position
                    refocus = previous.focusing
                } else {
                    // A partial translation may not cover the current page.
                    // Only go to the boundary named in the version menu.
                    start = ReadingViewport(page: previous.sourcePage < next.start ? 1 : next.pages)
                }
            } else if let requestedPage, (next.start...next.end).contains(requestedPage) {
                start = ReadingViewport(page: requestedPage - next.start + 1)
            }
            let opened = try ReadingSession(file: next, url: url, workspace: workspace, card: card,
                                            start: start, refocus: refocus)
            if previous == nil { opened.openingExcerpt = excerpt }
            previous?.close()
            session = opened
        } catch {
            guard !Task.isCancelled else { return }
            if let previous { previous.issue = error.localizedDescription }
            else { failure = error.localizedDescription }
        }
    }
}

private struct ReadingControls: View {
    @Bindable var session: ReadingSession
    @Environment(\.openURL) private var openURL
    let change: (PDFFile) -> Void
    @State private var jump = false
    @State private var find = false
    @State private var notes = false
    @State private var review = false
    @State private var added = false
    @State private var adding = false
    private var copies: [PDFFile] {
        session.workspace.documents.filter {
            $0.sharesSource(with: session.file) && $0.id != session.file.id &&
                ($0.origin.kind != session.file.origin.kind || $0.digest != session.file.digest)
        }
    }

    private func editionTitle(_ copy: PDFFile, versions: [PDFFile]) -> String {
        var text = copy.origin.kind.label
        if session.sourcePage < copy.start || session.sourcePage > copy.end {
            text += " · 跳至原文第 \(session.sourcePage < copy.start ? copy.start : copy.end) 页"
        } else if copy.origin.first != nil {
            text += " · 原文第 \(copy.start)–\(copy.end) 页"
        }
        if versions.contains(where: { $0.id != copy.id && $0.origin.kind == copy.origin.kind }) {
            text += " · " + copy.added.formatted(date: .numeric, time: .shortened)
        }
        return text
    }

    @ViewBuilder private var editions: some View {
        let versions = copies
        if !versions.isEmpty {
            Menu("阅读版本", systemImage: "doc.on.doc") {
                ForEach(versions) { copy in
                    Button(editionTitle(copy, versions: versions)) { change(copy) }
                        .accessibilityIdentifier("readerEdition-" + copy.origin.kind.rawValue)
                }
            }
            .accessibilityIdentifier("readerEditions")
            .accessibilityValue(session.file.origin.kind.label)
            .menuOrder(.fixed)
        }
    }

    private var excerptButton: some View {
        Button("摘录", systemImage: "text.quote") {
            guard !adding else { return }
            adding = true
            Task {
                added = await session.excerpt()
                adding = false
            }
        }
        .disabled(adding)
        .accessibilityIdentifier("excerpt")
        .accessibilityValue(Text(verbatim: String((session.selection ?? "").prefix(80))))
    }

    @ViewBuilder private func matchTools(_ index: Int) -> some View {
        let count = session.matches.hits.count
        Button("上一处", systemImage: "chevron.up") { session.showMatch(index - 1) }
            .disabled(index == 0 || session.analyzing)
            .accessibilityIdentifier("readerPreviousMatch")
        Button { find = true } label: {
            Text("\(index + 1) / \(count)").font(.callout.monospacedDigit())
        }
        .accessibilityLabel("查找结果，第 \(index + 1) 处，共 \(count) 处")
        .accessibilityIdentifier("matchCounter")
        Button("下一处", systemImage: "chevron.down") { session.showMatch(index + 1) }
            .disabled(index + 1 >= count || session.analyzing)
            .accessibilityIdentifier("readerNextMatch")
        Spacer()
        if session.card != nil && session.selection != nil { excerptButton }
        Button("结束查找", systemImage: "xmark") { session.endFind() }
            .accessibilityIdentifier("endFind")
    }

    @ViewBuilder private var pageTools: some View {
        Button("上一段", systemImage: "chevron.left") { session.move(-1) }
            .disabled(!session.canGoBack || session.analyzing)
            .accessibilityIdentifier("readerPrevious")
        Spacer()
        if session.card != nil && session.selection != nil {
            excerptButton
        } else {
            Button { session.toggleColumns() } label: {
                HStack(spacing: 5) {
                    Image(systemName: session.focusing ? "rectangle.split.2x1.fill" : "rectangle.split.2x1")
                    Text(session.label).font(.subheadline.weight(.medium))
                }
            }
            .disabled(session.analyzing)
            .accessibilityLabel(session.focusing ? "退出分栏阅读" : "分栏阅读")
            .accessibilityValue(session.label)
            .accessibilityIdentifier("readerColumn")
            .accessibilityHint(session.focusing ? "返回整页" : "按页面内容顺序放大")
        }
        if session.spread {
            Button(session.translated ? "看原文" : "看译文") { session.flip() }
                .accessibilityIdentifier("readerFlip")
                .accessibilityValue(session.translated ? "译文" : "原文")
                .disabled(session.analyzing)
        }
        editions
        Spacer()
        Button("下一段", systemImage: "chevron.right") { session.move(1) }
            .disabled(!session.canGoForward || session.analyzing)
            .accessibilityIdentifier("readerNext")
    }

    var body: some View {
        PDFSurface(session: session)
            .allowsHitTesting(!session.restoring)
            .accessibilityHidden(session.restoring)
            .overlay {
                if session.restoration == .unavailable {
                    ContentUnavailableView {
                        Label("无法恢复阅读位置", systemImage: "doc.text.magnifyingglass")
                    } description: {
                        Text("已保留上次的阅读进度。可以重新定位到第 \(session.page) 页的页首。")
                    } actions: {
                        Button("重新定位") { session.retryPage() }
                            .buttonStyle(.borderedProminent)
                            .accessibilityIdentifier("retryReadingPage")
                    }
                    .background(.background)
                }
            }
            .onReceive(NotificationCenter.default.publisher(for: .PDFViewPageChanged, object: session.view)) { _ in
                session.changePage()
            }
            .onReceive(NotificationCenter.default.publisher(for: .PDFViewSelectionChanged, object: session.view)) { _ in
                session.updateSelection()
            }
            .onReceive(NotificationCenter.default.publisher(for: .PDFViewScaleChanged, object: session.view)) { _ in
                session.scheduleSave()
            }
            .toolbar {
                if session.trail.canReturn {
                    ToolbarItem(placement: .topBarLeading) {
                        Button("回到跳转前", systemImage: "arrow.uturn.backward") { session.revisit() }
                            .accessibilityIdentifier("readerBack")
                    }
                }
                ToolbarItem(placement: .principal) {
                    if session.restoration == .locating {
                        ProgressView().accessibilityLabel("正在定位阅读位置")
                    } else if !session.restoring {
                        Button { jump = true } label: {
                            VStack(spacing: 0) {
                                Text("\(session.page) / \(session.file.pages)").font(.headline.monospacedDigit())
                                Text(session.file.origin.first == nil ? session.file.origin.kind.label :
                                     "\(session.file.origin.kind.label) · 源第 \(session.sourcePage) 页")
                                    .font(.caption2).foregroundStyle(.secondary)
                            }
                        }.accessibilityLabel("跳至页码，当前第 \(session.page) 页")
                            .accessibilityValue("\(session.file.origin.kind.label)，原文第 \(session.sourcePage) 页")
                            .accessibilityIdentifier("readerPage")
                    }
                }
                ToolbarItemGroup(placement: .topBarTrailing) {
                    Button("查找", systemImage: "magnifyingglass") { find = true }
                        .disabled(session.restoring)
                        .accessibilityIdentifier("readerFind")
                    Menu("阅读选项", systemImage: "ellipsis") {
                        if session.trail.canAdvance {
                            Button("前进", systemImage: "arrow.uturn.forward") { session.revisit(forward: true) }
                                .accessibilityIdentifier("readerForward")
                        }
                        if session.file.origin.review != nil {
                            Button("译稿核对", systemImage: "checklist") { review = true }
                                .accessibilityIdentifier("readerReview")
                        }
                        if let card = session.card {
                            Button("笔记与标签", systemImage: "square.and.pencil") { notes = true }
                                .accessibilityIdentifier("readerNotes")
                            BookmarkButton(card: card)
                            ReadButton(card: card)
                        }
                        Button("隐藏工具栏", systemImage: "rectangle.expand.vertical") { session.chrome = false }
                        PDFShare(file: session.file, url: session.url)
                    }
                    .accessibilityIdentifier("readerOptions")
                    .disabled(session.restoring)
                }
                ToolbarItemGroup(placement: .bottomBar) {
                    if let index = session.matches.current {
                        matchTools(index)
                    } else {
                        pageTools.disabled(session.restoring)
                    }
                }
            }
            .toolbar(session.chrome ? .visible : .hidden, for: .navigationBar, .bottomBar)
            .statusBarHidden(!session.chrome)
            .persistentSystemOverlays(session.chrome ? .automatic : .hidden)
            .overlay(alignment: .topLeading) {
                if !session.chrome {
                    Button("显示工具栏", systemImage: "ellipsis") { session.chrome = true }
                        .buttonStyle(.glass).padding(8).opacity(0.75)
                }
            }
            .overlay(alignment: .bottom) {
                if added {
                    Label("已添加到笔记", systemImage: "checkmark").padding().background(.regularMaterial, in: Capsule())
                        .padding().task {
                            try? await Task.sleep(for: .seconds(1.6))
                            added = false
                        }
                }
            }
            .sensoryFeedback(.success, trigger: added) { _, active in active }
            .sheet(isPresented: $jump) { PageOverview(session: session) }
            .sheet(isPresented: $review) {
                if let report = session.file.origin.review {
                    NavigationStack {
                        List {
                            QualityReport(report: report, edition: session.file.origin.kind, locate: { source in
                                guard let page = session.file.localPage(for: source) else { return }
                                review = false
                                session.jump(page)
                            }, repair: nil)
                        }
                        .navigationTitle("译稿核对")
                        .navigationBarTitleDisplayMode(.inline)
                        .toolbar {
                            ToolbarItem(placement: .confirmationAction) {
                                Button("完成") { review = false }.accessibilityIdentifier("closeReview")
                            }
                        }
                    }
                }
            }
            .sheet(isPresented: $find) { FindSheet(session: session) }
            .sheet(isPresented: $notes) { if let card = session.card { NoteEditor(card: card, reader: session) } }
            .alert("打开论文中的外部链接？", isPresented: Binding(get: { session.externalLink != nil },
                set: { if !$0 { session.externalLink = nil } }), presenting: session.externalLink) { url in
                Button("在浏览器中打开") {
                    openURL(url) { accepted in
                        if !accepted { session.issue = "此地址无法打开。" }
                    }
                }
                Button("取消", role: .cancel) {}
            } message: { url in Text(verbatim: url.absoluteString) }
            .alert("无法完成此操作", isPresented: Binding(get: { session.issue != nil },
                set: { if !$0 { session.issue = nil } })) {
                Button("好", role: .cancel) { session.issue = nil }
            } message: { Text(session.issue ?? "") }
    }
}
