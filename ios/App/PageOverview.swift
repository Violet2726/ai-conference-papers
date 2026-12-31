import SwiftUI
import CoreGraphics
import PapersCore

/// Rendering is serialized with analysis of this document. No PDFKit page or
/// document is transferred between the main thread and the analysis actor.
extension DocumentAnalysis {
    func thumbnail(_ index: Int, pixels: Int, equation: ReadingLandmark.EquationWindow? = nil) throws -> CGImage {
        try Task.checkCancellation()
        guard let document = CGPDFDocument(url as CFURL), let page = document.page(at: index),
              let image = try ReadingLandmark.thumbnail(of: page, pixels: pixels, equation: equation)
        else { throw PDFError.unreadable }
        return image
    }
}

struct PagePreview: View {
    let document: DocumentAnalysis
    let page: Int
    let size: CGFloat
    @Environment(\.displayScale) private var scale
    @State private var image: CGImage?
    @State private var unavailable = false

    var body: some View {
        Group {
            if let image {
                Image(decorative: image, scale: scale).resizable().scaledToFit()
                    .overlay { Rectangle().strokeBorder(.quaternary, lineWidth: 0.5) }
            } else {
                Rectangle().fill(Color(.secondarySystemFill))
                    .overlay { if unavailable { Image(systemName: "doc.richtext").foregroundStyle(.secondary) } }
            }
        }
        .frame(maxWidth: .infinity)
        .frame(height: size)
        .accessibilityHidden(true)
        .task(id: page) {
            image = nil
            unavailable = false
            do {
                let value = try await document.thumbnail(page, pixels: min(512, max(32, Int(size * scale))))
                if !Task.isCancelled { image = value }
            } catch { if !Task.isCancelled { unavailable = true } }
        }
        .onDisappear { image = nil }
    }
}

struct ContinueReading: View {
    @Environment(Workspace.self) private var workspace
    @State private var open: PDFFile?
    private var current: PDFFile? {
        guard workspace.tracking else { return nil }
        return workspace.documents.filter { $0.visited > 0 }.max { $0.visited < $1.visited }
    }

    var body: some View {
        if let current {
            Section("继续阅读") {
                Button { open = current } label: {
                    HStack(alignment: .center, spacing: 14) {
                        PagePreview(document: DocumentAnalysis(url: workspace.pdfs.url(current)),
                                    page: current.page, size: 80)
                            .id(current.id).frame(width: 58)
                        VStack(alignment: .leading, spacing: 6) {
                            Text(verbatim: current.origin.title).lineLimit(2).font(.headline)
                                .multilineTextAlignment(.leading).foregroundStyle(.primary)
                            Text("\(current.origin.kind.label) · 第 \(current.page) / \(current.pages) 页")
                                .font(.subheadline).foregroundStyle(.secondary)
                            ProgressView(value: Double(current.page), total: Double(current.pages))
                                .accessibilityHidden(true)
                        }
                    }.contentShape(Rectangle()).padding(.vertical, 5)
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("continueReading")
            }
            .fullScreenCover(item: $open) { PDFReader(file: $0) }
        }
    }
}

private enum IndexMode: String, CaseIterable {
    case pages = "页面", sections = "章节", figures = "图表", equations = "公式"

    func includes(_ item: ReadingLandmark) -> Bool {
        switch self {
        case .pages: false
        case .sections: item.kind == .section
        case .figures: [.figure, .table, .algorithm].contains(item.kind)
        case .equations: item.kind == .equation
        }
    }
}

struct PageOverview: View {
    let session: ReadingSession
    @Environment(\.dismiss) private var dismiss
    @State private var number = ""
    @State private var mode = IndexMode.pages
    @Environment(\.dynamicTypeSize) private var type
    @ScaledMetric(relativeTo: .body) private var cellWidth: CGFloat = 92
    private var page: Int? {
        guard let page = Int(number), (1...session.file.pages).contains(page) else { return nil }
        return page
    }

    private func navigate(to page: Int) {
        session.jump(page)
        dismiss()
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 12) {
                if type.isAccessibilitySize {
                    picker.pickerStyle(.menu)
                } else {
                    picker.pickerStyle(.segmented).padding(.horizontal)
                }
                if mode == .pages {
                    pages
                } else {
                    LandmarkIndex(session: session, mode: mode)
                        .id(mode == .sections)
                }
            }
            .navigationTitle("浏览论文")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() } }
                if mode == .pages {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("前往") { if let page { navigate(to: page) } }
                            .disabled(page == nil).accessibilityIdentifier("jumpGo")
                    }
                }
            }
        }.presentationDetents([.large, .medium]).onAppear { number = String(session.page) }
    }

    private var picker: some View {
        Picker("浏览方式", selection: $mode) {
            ForEach(IndexMode.allCases, id: \.self) { item in Text(item.rawValue).tag(item) }
        }
    }

    @ViewBuilder private var pages: some View {
        HStack {
            TextField("页码", text: $number).textFieldStyle(.roundedBorder)
                .keyboardType(.numberPad).frame(width: 76)
                .accessibilityIdentifier("jumpInput")
            Text("/ \(session.file.pages)").foregroundStyle(.secondary).monospacedDigit()
            if session.file.pages > 1 {
                Slider(value: Binding(get: { Double(page ?? session.page) },
                                      set: { number = String(Int($0)) }),
                       in: 1...Double(session.file.pages), step: 1)
                    .accessibilityLabel("浏览页面")
            }
        }.padding(.horizontal)
        ScrollViewReader { scroll in
            ScrollView {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: min(152, cellWidth)), spacing: 14)], spacing: 18) {
                    ForEach(1...session.file.pages, id: \.self) { index in
                        Button { navigate(to: index) } label: {
                            VStack(spacing: 6) {
                                PagePreview(document: session.analysis, page: index, size: min(170, cellWidth * 1.27))
                                    .padding(4)
                                    .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 5))
                                    .overlay {
                                        if index == page {
                                            RoundedRectangle(cornerRadius: 5).strokeBorder(.tint, lineWidth: 2)
                                        }
                                    }
                                Text(String(index)).font(.caption.monospacedDigit())
                                    .foregroundStyle(index == page ? Color.accentColor : Color.secondary)
                            }
                        }
                        .buttonStyle(.plain).id(index)
                        .accessibilityLabel("第 \(index) 页")
                        .accessibilityAddTraits(index == page ? .isSelected : [])
                        .accessibilityIdentifier("page-\(index)")
                    }
                }.padding()
            }
            .scrollDismissesKeyboard(.interactively)
            .onChange(of: page, initial: true) { _, target in
                if let target { scroll.scrollTo(target, anchor: .center) }
            }
        }
    }
}
private struct LandmarkIndex: View {
    let session: ReadingSession
    let mode: IndexMode
    @Environment(\.dismiss) private var dismiss
    @State private var contents: DocumentContents?
    @State private var progress: Double = 0
    @State private var failure = false
    @State private var filter = ""

    var body: some View {
        Group {
            if let contents {
                let items = contents.entries.filter(mode.includes)
                if items.isEmpty {
                    ContentUnavailableView("未识别到\(mode.rawValue)", systemImage: "doc.text.magnifyingglass",
                        description: Text("可切换到页面浏览缩略图，或使用全文查找。"))
                } else {
                    index(items, from: contents)
                }
            } else if failure {
                ContentUnavailableView("无法读取\(mode.rawValue)", systemImage: "doc.badge.ellipsis",
                    description: Text("请检查本地文件是否完整。"))
            } else {
                ProgressView(value: progress) { Text("读取\(mode.rawValue)") }.padding()
            }
        }
        .task {
            guard contents == nil else { return }
            let side: ReadingLandmark.Side? = session.spread ? (session.translated ? .right : .left) : nil
            do {
                let result = try await session.analysis.index(preferOutline: mode == .sections, side: side) { page, total in
                    progress = Double(page) / Double(total)
                }
                if !Task.isCancelled { contents = result }
            } catch { if !Task.isCancelled { failure = true } }
        }
        .onChange(of: mode) { filter = "" }
    }

    @ViewBuilder private func index(_ items: [ReadingLandmark], from contents: DocumentContents) -> some View {
        let query = filter.trimmingCharacters(in: .whitespacesAndNewlines)
        let visible = items.enumerated().filter { query.isEmpty || $0.element.title.localizedStandardContains(query) }
        let list = List {
            Section {
                ForEach(visible, id: \.offset) { index, mark in
                    Button {
                        session.jump(mark.page, landmark: mark)
                        dismiss()
                    } label: {
                        row(mark)
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("\(mark.kind.rawValue)-\(index)")
                }
            } header: {
                Text(contents.inferred ? "根据版面识别，可能有遗漏" : "PDF 目录")
            } footer: {
                if contents.truncated { Text("目录过长，仅显示部分条目。") }
            }
        }
        .listStyle(.plain)
        .overlay {
            if visible.isEmpty { ContentUnavailableView.search(text: query) }
        }
        if items.count > 12 {
            list.searchable(text: $filter, prompt: "按编号或标题筛选")
        } else {
            list
        }
    }

    private func row(_ mark: ReadingLandmark) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                if mark.kind == .equation {
                    Text("公式 \(mark.title)").font(.callout.weight(.medium))
                } else {
                    Text(verbatim: mark.title)
                        .font(mark.kind == .section && mark.level == 0 ? .body.weight(.medium) : .callout)
                        .multilineTextAlignment(.leading)
                        .padding(.leading, CGFloat(min(mark.level, 3) * 14))
                }
                Spacer(minLength: 4)
                let source = session.file.start + mark.page - 1
                Text(session.file.start == 1 ? String(mark.page) : "原文 \(source)")
                    .font(.callout.monospacedDigit())
                    .foregroundStyle(mark.page == session.page ? Color.accentColor : Color.secondary)
                    .accessibilityLabel(session.file.start == 1 ? "第 \(mark.page) 页" : "原文第 \(source) 页")
            }
            if let window = mark.window {
                EquationExcerpt(document: session.analysis, page: mark.page, window: window)
            }
        }
        .padding(.vertical, 3)
        .contentShape(Rectangle())
    }
}

private struct EquationExcerpt: View {
    let document: DocumentAnalysis
    let page: Int
    let window: ReadingLandmark.EquationWindow
    @State private var image: CGImage?
    @State private var unavailable = false
    @Environment(\.displayScale) private var scale

    var body: some View {
        Group {
            if let image {
                Image(decorative: image, scale: scale).resizable().scaledToFit()
                    .clipShape(RoundedRectangle(cornerRadius: 4))
            } else if !unavailable {
                ProgressView().controlSize(.small)
            }
        }
        .frame(maxWidth: .infinity)
        .frame(height: unavailable ? 0 : 76)
        .accessibilityHidden(true)
        .task {
            let preview = try? await document.thumbnail(page, pixels: min(1024, Int(350 * scale)),
                                                       equation: window)
            if !Task.isCancelled {
                image = preview
                unavailable = preview == nil
            }
        }
        .onDisappear { image = nil }
    }
}
