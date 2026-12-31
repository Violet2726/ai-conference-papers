import SwiftUI
import PapersCore

@main
struct PapersApp: App {
    @State private var catalog: Catalog?
    @State private var failure: String?

    var body: some Scene {
        WindowGroup {
            Group {
                if let catalog {
                    SearchView(catalog: catalog)
                } else if let failure {
                    ContentUnavailableView("目录无法打开", systemImage: "books.vertical", description: Text(failure))
                } else {
                    ProgressView("正在打开离线目录").task {
                        do {
                            guard let url = Bundle.main.url(forResource: "Catalog", withExtension: "sqlite") else {
                                throw CatalogError.integrity
                            }
                            catalog = try await Task.detached(priority: .userInitiated) { try Catalog(url: url) }.value
                        } catch { failure = error.localizedDescription }
                    }
                }
            }
            .onReceive(NotificationCenter.default.publisher(for: UIApplication.didReceiveMemoryWarningNotification)) { _ in
                Task { await catalog?.releaseCaches() }
            }
        }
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

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("\(paper.venue) \(String(paper.year))").foregroundStyle(.tint)
                if let presentation = paper.presentation { Text(presentation).foregroundStyle(.secondary) }
                if paper.inactive { Text("已撤回").foregroundStyle(.red) }
            }
            .font(.subheadline.weight(.medium))
            Text(verbatim: paper.title).font(.headline).fixedSize(horizontal: false, vertical: true)
            Text(verbatim: paper.authors.joined(separator: ", ")).lineLimit(2).font(.subheadline).foregroundStyle(.secondary)
        }
        .padding(.vertical, 6)
        .accessibilityElement(children: .combine)
    }
}
