import SwiftUI
import PDFKit
import PapersCore

struct PDFReader: View {
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    let file: PDFFile
    var requestedPage: Int?
    @State private var session: ReadingSession?
    @State private var failure: String?

    var body: some View {
        NavigationStack {
            Group {
                if let session {
                    ReadingControls(session: session) { next in
                        session.close()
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
                start = (previous.sourcePage - next.start + 1, nil)
            } else if let requestedPage, (next.start...next.end).contains(requestedPage) {
                start = (requestedPage - next.start + 1, nil)
            }
            session = try ReadingSession(file: next, url: url, workspace: workspace, card: card, start: start)
        } catch {
            if let previous { previous.issue = error.localizedDescription }
            else { failure = error.localizedDescription }
        }
    }
}

private struct ReadingControls: View {
    @Bindable var session: ReadingSession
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
                    Button("上一段", systemImage: "chevron.left") { session.move(-1) }
                        .disabled(!session.canGoBack || session.analyzing)
                        .accessibilityIdentifier("readerPrevious")
                    Spacer()
                    if session.card != nil && session.selection != nil {
                        Button("摘录", systemImage: "text.quote") {
                            Task { await session.excerpt(); added = session.issue == nil }
                        }.accessibilityIdentifier("excerpt")
                    } else {
                        Button { session.toggleColumns() } label: {
                            Label(session.label, systemImage: session.focusing ? "rectangle.split.2x1.fill" : "rectangle.split.2x1")
                                .labelStyle(.titleAndIcon)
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
            .sheet(isPresented: $jump) { JumpSheet(session: session) }
            .sheet(isPresented: $find) { FindSheet(session: session) }
            .sheet(isPresented: $notes) { if let card = session.card { NoteEditor(card: card) } }
            .alert("无法完成此操作", isPresented: Binding(get: { session.issue != nil },
                set: { if !$0 { session.issue = nil } })) {
                Button("好", role: .cancel) { session.issue = nil }
            } message: { Text(session.issue ?? "") }
    }
}

private struct JumpSheet: View {
    let session: ReadingSession
    @Environment(\.dismiss) private var dismiss
    @State private var number = ""
    private var page: Int? {
        guard let page = Int(number), (1...session.file.pages).contains(page) else { return nil }
        return page
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    HStack {
                        TextField("页码", text: $number)
                            .keyboardType(.numberPad).accessibilityIdentifier("jumpInput")
                        Text("/ \(session.file.pages)").foregroundStyle(.secondary)
                    }
                    if session.file.pages > 1 {
                        Slider(value: Binding(get: { Double(page ?? session.page) },
                                              set: { number = String(Int($0)) }),
                               in: 1...Double(session.file.pages), step: 1)
                    }
                } footer: { Text(session.file.origin.title) }
            }
            .navigationTitle("前往页面")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("前往") { if let page { session.jump(page); dismiss() } }
                        .disabled(page == nil).accessibilityIdentifier("jumpGo")
                }
            }
        }.presentationDetents([.medium, .large]).onAppear { number = String(session.page) }
    }
}

private struct FindSheet: View {
    let session: ReadingSession
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""
    @State private var hits = [PDFHit]()
    @State private var busy = false
    @State private var failure: String?

    var body: some View {
        NavigationStack {
            List {
                if !hits.isEmpty {
                    Section(hits.count == DocumentAnalysis.hitLimit ? "仅显示前 \(hits.count) 处" : "找到 \(hits.count) 处") {
                        ForEach(hits) { hit in
                            Button {
                                dismiss()
                                session.show(hit)
                            } label: {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text("第 \(hit.page) 页").font(.subheadline.bold())
                                    Text(verbatim: hit.context).foregroundStyle(.primary).font(.callout).lineLimit(4)
                                }
                            }.accessibilityIdentifier("pdfHit-\(hit.id)")
                        }
                    }
                }
            }
            .overlay {
                if busy { ProgressView() }
                else if let failure { ContentUnavailableView(failure, systemImage: "doc.text") }
                else if !query.isEmpty && hits.isEmpty { ContentUnavailableView.search(text: query) }
            }
            .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always), prompt: "查找 PDF 文本")
            .navigationTitle("全文查找").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("完成") { dismiss() } }
            .task(id: query) {
                let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
                hits = []
                failure = nil
                busy = !text.isEmpty
                guard !text.isEmpty else { return }
                do {
                    try await Task.sleep(for: .milliseconds(280))
                    let results = try await session.analysis.find(text)
                    try Task.checkCancellation()
                    hits = results
                } catch {
                    if Task.isCancelled { return }
                    failure = error.localizedDescription
                }
                busy = false
            }
        }
    }
}
