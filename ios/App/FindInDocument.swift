import SwiftUI
import PapersCore

/// Scoped to a single open PDF. Ordered hits survive dismissing the search
/// sheet but neither the term nor page text is written to the library.
@MainActor @Observable final class DocumentMatches {
    private let analysis: DocumentAnalysis
    @ObservationIgnored private var task: Task<Void, Never>?
    var query = "" { didSet { if query != oldValue { search() } } }
    private(set) var hits = [PDFHit]()
    private(set) var busy = false
    private(set) var progress: Double = 0
    private(set) var failure: String?
    var current: Int?

    init(_ analysis: DocumentAnalysis) { self.analysis = analysis }

    func close() {
        task?.cancel()
        task = nil
    }

    private func search() {
        close()
        let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
        hits = []
        current = nil
        progress = 0
        failure = nil
        busy = !text.isEmpty
        guard !text.isEmpty else { return }
        task = Task {
            defer { if !Task.isCancelled { busy = false } }
            do {
                try await Task.sleep(for: .milliseconds(280))
                try await analysis.find(text) { [weak self] rows, page, total in
                    guard let self, !Task.isCancelled else { return }
                    hits.append(contentsOf: rows)
                    progress = Double(page) / Double(total)
                }
            } catch let error as PDFError {
                if !Task.isCancelled { failure = error.localizedDescription }
            } catch {
                if !Task.isCancelled { failure = "未能查完全部页面，请尝试更短的词组。" }
            }
        }
    }
}
private extension PDFHit {
    var emphasis: AttributedString {
        var text = AttributedString(snippet.before)
        var hit = AttributedString(snippet.hit)
        hit.inlinePresentationIntent = .stronglyEmphasized
        hit.foregroundColor = .accentColor
        text.append(hit)
        text.append(AttributedString(snippet.after))
        return text
    }
}

struct FindSheet: View {
    let session: ReadingSession
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        @Bindable var search = session.matches
        NavigationStack {
            ScrollViewReader { scroll in
                List {
                    if !search.hits.isEmpty {
                        if let failure = search.failure {
                            Label(failure, systemImage: "exclamationmark.triangle").font(.callout)
                        }
                        Section(search.hits.count == DocumentAnalysis.hitLimit ? "仅显示前 \(search.hits.count) 处" : "找到 \(search.hits.count) 处") {
                            ForEach(search.hits.enumerated(), id: \.element.id) { index, hit in
                                Button {
                                    dismiss()
                                    session.showMatch(index)
                                } label: {
                                    VStack(alignment: .leading, spacing: 4) {
                                        HStack {
                                            Text(session.pageLabel(hit.page))
                                            if search.current == index { Image(systemName: "checkmark") }
                                        }.font(.caption.weight(.semibold)).foregroundStyle(.tint)
                                        Text(hit.emphasis).foregroundStyle(Color.primary).font(.callout).lineLimit(4)
                                    }.contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)
                                .id(hit.id)
                                .accessibilityAddTraits(search.current == index ? .isSelected : [])
                                .accessibilityIdentifier("pdfHit-\(hit.id)")
                            }
                        }
                    }
                }
                .onAppear {
                    if let i = search.current, search.hits.indices.contains(i) {
                        scroll.scrollTo(search.hits[i].id, anchor: .center)
                    }
                }
                .scrollDismissesKeyboard(.interactively)
                .overlay(alignment: .top) {
                    if search.busy && search.progress > 0 { ProgressView(value: search.progress).accessibilityLabel("查找进度") }
                }
                .overlay {
                    if search.busy && search.hits.isEmpty { ProgressView() }
                    else if let failure = search.failure, search.hits.isEmpty { ContentUnavailableView(failure, systemImage: "doc.text") }
                    else if !search.query.isEmpty && search.hits.isEmpty { ContentUnavailableView.search(text: search.query) }
                }
            }
            .searchable(text: $search.query, placement: .navigationBarDrawer(displayMode: .always), prompt: "查找 PDF 文本")
            .navigationTitle("全文查找").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("完成") { dismiss() } }
        }
    }
}
