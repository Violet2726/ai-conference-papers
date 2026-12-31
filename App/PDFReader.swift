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

    var body: some View {
        NavigationStack {
            Group {
                if let session {
                    ReadingControls(session: session) { next in
                        Task { await open(next, from: session) }
                    }
                    .id(session.file.id)
                } else if let failure {
                    ContentUnavailableView("无法阅读", systemImage: "doc.badge.ellipsis", description: Text(failure))
                } else { ProgressView("打开 PDF") }
            }
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭", systemImage: "xmark") { dismiss() }.accessibilityIdentifier("readerClose")
                }
            }
        }
        .task { if session == nil { await open(file) } }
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
            if let previous, next.source == previous.file.source, (next.start...next.end).contains(previous.sourcePage) {
                start = previous.location(in: next)
            } else if let requestedPage, (next.start...next.end).contains(requestedPage) {
                start = ReadingViewport(page: requestedPage - next.start + 1)
            }
            let opened = try ReadingSession(file: next, url: url, workspace: workspace, card: card, start: start)
            if previous == nil { opened.openingExcerpt = excerpt }
            previous?.close()
            session = opened
        } catch {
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
    @State private var added = false
    private var copies: [PDFFile] {
        session.workspace.documents.filter {
            $0.source == session.file.source && $0.id != session.file.id &&
                ($0.start...$0.end).contains(session.sourcePage)
        }
    }

    private var excerptButton: some View {
        Button("摘录", systemImage: "text.quote") {
            Task { await session.excerpt(); added = session.issue == nil }
        }.accessibilityIdentifier("excerpt")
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
            .accessibilityValue(session.label)
            .accessibilityIdentifier("readerColumn")
            .accessibilityHint(session.focusing ? "返回整页" : "按页面内容顺序放大")
        }
        if session.spread {
            Button(session.translated ? "看原文" : "看译文") { session.flip() }
        }
        Spacer()
        Button("下一段", systemImage: "chevron.right") { session.move(1) }
            .disabled(!session.canGoForward || session.analyzing)
            .accessibilityIdentifier("readerNext")
    }

    var body: some View {
        PDFSurface(session: session)
            .onGeometryChange(for: CGSize.self, of: { $0.size }) { _ in session.resize() }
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
                    Button { jump = true } label: {
                        VStack(spacing: 0) {
                            Text("\(session.page) / \(session.file.pages)").font(.headline.monospacedDigit())
                            Text(session.file.start == 1 ? session.file.origin.kind.label : "源文件第 \(session.sourcePage) 页")
                                .font(.caption2).foregroundStyle(.secondary)
                        }
                    }.accessibilityLabel("跳至页码，当前第 \(session.page) 页").accessibilityIdentifier("readerPage")
                }
                ToolbarItemGroup(placement: .topBarTrailing) {
                    Button("查找", systemImage: "magnifyingglass") { find = true }
                        .accessibilityIdentifier("readerFind")
                    Menu("阅读选项", systemImage: "ellipsis") {
                        if session.trail.canAdvance {
                            Button("前进", systemImage: "arrow.uturn.forward") { session.revisit(forward: true) }
                                .accessibilityIdentifier("readerForward")
                        }
                        if let card = session.card {
                            Button("笔记与标签", systemImage: "square.and.pencil") { notes = true }
                            BookmarkButton(card: card)
                            ReadButton(card: card)
                        }
                        if !copies.isEmpty {
                            Section("切换到同源文件") {
                                ForEach(copies) { copy in
                                    Button(copy.origin.kind.label + " · " + copy.added.formatted(date: .numeric, time: .shortened)) {
                                        change(copy)
                                    }
                                }
                            }
                        }
                        Button("隐藏工具栏", systemImage: "rectangle.expand.vertical") { session.chrome = false }
                        ShareLink(item: session.url) { Label("分享 PDF", systemImage: "square.and.arrow.up") }
                    }
                }
                ToolbarItemGroup(placement: .bottomBar) {
                    if let index = session.matches.current {
                        matchTools(index)
                    } else {
                        pageTools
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
