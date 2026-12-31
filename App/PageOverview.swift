import SwiftUI
import CoreGraphics
import PapersCore

/// Rendering is serialized with analysis of this document. No PDFKit page or
/// document is transferred between the main thread and the analysis actor.
extension DocumentAnalysis {
    func thumbnail(_ index: Int, pixels: Int) throws -> CGImage {
        try Task.checkCancellation()
        guard let document = CGPDFDocument(url as CFURL), let page = document.page(at: index),
              (32...512).contains(pixels) else { throw PDFError.unreadable }
        let box = page.getBoxRect(.cropBox)
        let rotated = page.rotationAngle % 180 != 0
        let w = rotated ? box.height : box.width
        let h = rotated ? box.width : box.height
        guard w >= 1, h >= 1, w.isFinite, h.isFinite else { throw PDFError.unreadable }
        let factor = CGFloat(pixels) / max(w, h)
        let width = max(1, Int((w * factor).rounded()))
        let height = max(1, Int((h * factor).rounded()))
        guard let surface = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
            bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
        else { throw PDFError.unreadable }
        let area = CGRect(x: 0, y: 0, width: width, height: height)
        surface.setFillColor(gray: 1, alpha: 1)
        surface.fill(area)
        surface.concatenate(page.getDrawingTransform(.cropBox, rect: area, rotate: 0, preserveAspectRatio: true))
        surface.drawPDFPage(page)
        try Task.checkCancellation()
        guard let image = surface.makeImage() else { throw PDFError.unreadable }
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

struct PageOverview: View {
    let session: ReadingSession
    @Environment(\.dismiss) private var dismiss
    @State private var number = ""
    @State private var sections = false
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
                if sections {
                    SectionIndex(session: session)
                } else {
                    pages
                }
            }
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() } }
                ToolbarItem(placement: .principal) {
                    Picker("浏览方式", selection: $sections) {
                        Text("页面").tag(false)
                        Text("章节").tag(true)
                    }.pickerStyle(.segmented).fixedSize()
                }
                if !sections {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("前往") { if let page { navigate(to: page) } }
                            .disabled(page == nil).accessibilityIdentifier("jumpGo")
                    }
                }
            }
        }.presentationDetents([.large, .medium]).onAppear { number = String(session.page) }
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

private struct SectionIndex: View {
    let session: ReadingSession
    @Environment(\.dismiss) private var dismiss
    @State private var contents: DocumentContents?
    @State private var progress: Double = 0
    @State private var failure: String?

    var body: some View {
        Group {
            if let contents, !contents.headings.isEmpty {
                List {
                    Section {
                        ForEach(Array(contents.headings.enumerated()), id: \.offset) { index, heading in
                            Button {
                                session.jump(heading.page, heading: heading.point)
                                dismiss()
                            } label: {
                                HStack(alignment: .firstTextBaseline, spacing: 12) {
                                    Text(verbatim: heading.title)
                                        .font(heading.level == 0 ? .body.weight(.medium) : .callout)
                                        .multilineTextAlignment(.leading)
                                        .padding(.leading, CGFloat(min(heading.level, 3) * 14))
                                    Spacer(minLength: 4)
                                    Text(String(heading.page)).font(.callout.monospacedDigit())
                                        .foregroundStyle(heading.page == session.page ? Color.accentColor : Color.secondary)
                                        .accessibilityLabel("第 \(heading.page) 页")
                                }.contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityIdentifier("section-\(index)")
                        }
                    } header: {
                        Text(contents.inferred ? "根据版面识别，可能有遗漏" : "PDF 目录")
                    } footer: {
                        if contents.truncated { Text("目录过长，仅显示部分条目。") }
                    }
                }.listStyle(.plain)
            } else if contents != nil || failure != nil {
                ContentUnavailableView("未找到可用目录", systemImage: "list.bullet.rectangle",
                    description: Text(failure ?? "可切换到页面浏览缩略图，或使用全文查找。"))
            } else {
                ProgressView(value: progress) { Text("读取章节") }.padding()
            }
        }
        .task {
            guard contents == nil else { return }
            do {
                contents = try await session.analysis.sections { page, total in
                    progress = Double(page) / Double(total)
                }
            } catch { if !Task.isCancelled { failure = error.localizedDescription } }
        }
    }
}
