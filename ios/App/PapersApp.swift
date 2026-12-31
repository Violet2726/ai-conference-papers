import SwiftUI
import PapersCore

@main
struct PapersApp: App {
    @Environment(\.scenePhase) private var phase
    @State private var session: Workspace?
    @State private var incoming: IncomingPDF?
    @State private var failure: String?
    @State private var attempt = 0
    @State private var privacy = ScreenPrivacy()

    var body: some Scene {
        WindowGroup {
            Group {
                if let session {
                    PapersTabs(workspace: session, replace: { next in
                        session.stop()
                        self.session = next
                    })
                    .modifier(PDFImportPresenter(incoming: $incoming))
                    .environment(session)
                    .id(session.id)
                    .onChange(of: phase) { _, next in
                        if next == .background && session.downloads.progress != nil { session.downloads.pause() }
                    }
                    .task(id: phase) {
                        guard phase == .active else { return }
                        await session.foreground()
                    }
                    .onReceive(NotificationCenter.default.publisher(for: UIApplication.didReceiveMemoryWarningNotification)) { _ in
                        Task { await session.catalog.releaseCaches() }
                    }
                } else if let failure {
                    ContentUnavailableView {
                        Label("无法打开书库", systemImage: "books.vertical")
                    } description: { Text(failure) } actions: {
                        Button("重试") { self.failure = nil; attempt += 1 }
                    }
                } else {
                    ProgressView("正在打开书库").task(id: attempt) {
                        do {
                            guard let url = Bundle.main.url(forResource: "CatalogSeed", withExtension: "json") else {
                                throw CatalogError.integrity
                            }
                            let started = ContinuousClock.now
                            let catalog = try await Task.detached(priority: .userInitiated) {
                                let background = ContinuousClock.now
                                BackupView.removeInterruptedExports()
                                let location = URL.applicationSupportDirectory.appending(path: "Catalog", directoryHint: .isDirectory)
                                let opened = try Catalog(directory: location, seed: url)
                                LocalTiming.report("Catalog background", since: background)
                                return opened
                            }.value
                            LocalTiming.report("Catalog open", since: started)
                            let cloud = Cloud()
                            let keychain = ContinuousClock.now
                            let account = try await cloud.restore()
                            LocalTiming.report("Session restore", since: keychain)
                            let downloads = await CatalogDownloads(catalog)
                            session = try await Workspace(downloads: downloads, cloud: cloud, account: account)
                            Installation.localOpenTime = started.duration(to: .now)
                            LocalTiming.report("Workspace ready", since: started)
                            Installation.recordLaunch()
                        } catch { failure = error.localizedDescription }
                    }
                }
            }
            .onOpenURL { url in
                guard url.isFileURL, url.pathExtension.lowercased() == "pdf",
                      url.host == nil || url.host == "" || url.host == "localhost" else { return }
                incoming = IncomingPDF(url: url)
            }
            .onReceive(NotificationCenter.default.publisher(for: UIScene.willDeactivateNotification)) { note in
                privacy.conceal(note.object as? UIScene)
            }
            .onReceive(NotificationCenter.default.publisher(for: UIScene.didActivateNotification)) { _ in
                privacy.reveal()
            }
        }
    }
}

enum SectionTab: Hashable { case library, search, translation }

struct PapersTabs: View {
    @Bindable var workspace: Workspace
    let replace: (Workspace) -> Void
    @State private var selected = SectionTab.search
    @State private var query = Query()
    @State private var searchSession = UUID()

    var body: some View {
        TabView(selection: $selected) {
            Tab("书库", systemImage: "books.vertical", value: .library) {
                LibraryView(account: $workspace.presentAccount) { saved in
                    query = saved
                    searchSession = UUID()
                    selected = .search
                }
            }
            Tab("翻译", systemImage: "character.book.closed", value: .translation) {
                TranslationsView(account: $workspace.presentAccount)
            }.badge(workspace.translations.current.count)
            Tab(value: .search, role: .search) {
                NavigationStack { SearchView(query: $query) }
                    .id(searchSession)
            }
        }
        .onAppear { LocalTiming.report("Tabs visible") }
        .onChange(of: workspace.pin) { searchSession = UUID() }
        .onChange(of: selected) { LocalTiming.report("Tab changed") }
        .sheet(isPresented: $workspace.presentAccount) { AccountView(replace: replace) }
        .alert("未完成操作", isPresented: Binding(get: { workspace.issue != nil }, set: { if !$0 { workspace.issue = nil } })) {
            Button("好", role: .cancel) { workspace.issue = nil }
        } message: { Text(workspace.issue ?? "") }
    }
}

struct AccountButton: View {
    @Environment(Workspace.self) private var workspace
    @Binding var presented: Bool

    var body: some View {
        Button("账号与设置", systemImage: workspace.expired || !workspace.data.conflicts.isEmpty
               ? "person.crop.circle.badge.exclamationmark" : "person.crop.circle") {
            presented = true
        }.accessibilityIdentifier("account")
    }
}

extension Query.Sort {
    var label: String {
        switch self {
        case .relevance: "相关性"
        case .year: "最新优先"
        case .oldest: "最早优先"
        case .title: "标题顺序"
        }
    }
}

struct PaperRow: View {
    let paper: Paper
    let evidence: SearchEvidence?
    let marked: Bool
    let read: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("\(paper.venue) \(String(paper.year))").foregroundStyle(.tint)
                if let presentation = paper.presentation { Text(presentation).foregroundStyle(.secondary) }
                if marked { Image(systemName: "bookmark.fill").foregroundStyle(.tint).accessibilityLabel("已收藏") }
                if read { Image(systemName: "checkmark.circle").foregroundStyle(.secondary).accessibilityLabel("已读") }
                if paper.inactive { Text("已撤回").foregroundStyle(.red) }
            }
            .font(.subheadline.weight(.medium))
            Text(evidence?.highlight(paper.title, in: "title") ?? AttributedString(paper.title))
                .font(.headline).fixedSize(horizontal: false, vertical: true)
            PaperByline(paper: paper, matches: evidence?.matches ?? [], compact: true)
                .font(.subheadline).foregroundStyle(.secondary)
        }
        .padding(.vertical, 6)
        .accessibilityElement(children: .combine)
    }
}
