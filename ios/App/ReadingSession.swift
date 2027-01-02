import SwiftUI
import PDFKit
import PapersCore

@MainActor @Observable
final class ReadingSession {
    let file: PDFFile
    let url: URL
    let analysis: DocumentAnalysis
    let matches: DocumentMatches
    @ObservationIgnored let view = ReadingPDFView(frame: .zero)
    @ObservationIgnored private var analysisTask: Task<Void, Never>?
    @ObservationIgnored private var saveTask: Task<Void, Never>?
    @ObservationIgnored private var lastSaved: ReadingViewport?
    @ObservationIgnored private var saving: ReadingViewport?
    @ObservationIgnored private var lastWrite = 0
    @ObservationIgnored private var positioning = false
    @ObservationIgnored private var closed = false
    enum Restoration { case locating, unavailable, ready }
    private(set) var restoration = Restoration.locating
    var restoring: Bool { restoration != .ready }
    @ObservationIgnored private var oldWidth: CGFloat = 0
    private(set) var page: Int
    private(set) var areas: [ReadingRegion] = [.full]
    private(set) var area = 0
    private(set) var focusing = false
    private(set) var analyzing = false
    private(set) var translated = false
    var selection: String?
    var openingExcerpt: PDFExcerpt?
    private(set) var trail = ReadingTrail()
    var externalLink: URL?
    var issue: String?
    var chrome = true
    private let initial: ReadingViewport
    private let refocus: Bool
    let workspace: Workspace
    let card: Paper?
    var spread: Bool { file.origin.kind == .bilingual }
    var sourcePage: Int { file.sourcePage(for: page) }

    func pageLabel(_ local: Int) -> String {
        file.start == 1 ? "第 \(local) 页" : "原文第 \(file.sourcePage(for: local)) 页"
    }

    var label: String {
        if analyzing { return "分析版面" }
        if focusing {
            switch areas[area].part {
            case .left: return "左栏"
            case .right: return "右栏"
            case .span: return "跨栏"
            case .page: return "整页"
            }
        }
        return "分栏"
    }
    var canGoBack: Bool { page > 1 || (focusing && area > 0) }
    var canGoForward: Bool { page < file.pages || (focusing && area + 1 < areas.count) }

    init(file: PDFFile, url: URL, workspace: Workspace, card: Paper?, start: ReadingViewport,
         refocus: Bool = false) throws {
        self.refocus = refocus
        self.file = file
        self.url = url
        self.workspace = workspace
        self.card = card
        let document = DocumentAnalysis(url: url)
        analysis = document
        matches = DocumentMatches(document)
        page = min(file.pages, max(1, start.page))
        initial = start
        translated = file.origin.kind == .bilingual && (start.point?.x ?? 0) >= 0.5
        let started = ContinuousClock.now
        guard let doc = PDFDocument(url: url), doc.pageCount == file.pages else { throw PDFError.unreadable }
        view.displayMode = .singlePageContinuous
        view.displayDirection = .vertical
        view.displayBox = .cropBox
        view.displaysPageBreaks = true
        view.pageBreakMargins = UIEdgeInsets(top: 5, left: 0, bottom: 5, right: 0)
        view.backgroundColor = .secondarySystemBackground
        view.document = doc
        view.autoScales = true
        view.accessibilityIdentifier = "pdfViewport"
        LocalTiming.report("PDFKit opened", since: started)
    }

    func resize() {
        guard !closed, !positioning, view.window != nil, !view.bounds.isEmpty,
              abs(view.bounds.width - oldWidth) > 1 else { return }
        let old = oldWidth
        oldWidth = view.bounds.width
        if restoring {
            restore()
        } else {
            let point = viewport(relativeTo: old)
            position(at: page, region: focusing ? areas[area] : base, point: point?.point, widthRatio: point?.widthRatio)
        }
    }

    func retryPage() {
        guard restoration == .unavailable, !closed, view.window != nil, !view.bounds.isEmpty else { return }
        restore(fitPage: true)
    }

    private func restore(fitPage: Bool = false) {
        restoration = .locating
        view.autoScales = false
        view.layoutDocumentView()
        if let target = view.document?.page(at: page - 1) { view.go(to: target) }
        position(at: page, region: base, point: fitPage ? nil : initial.point,
                 widthRatio: fitPage ? nil : initial.widthRatio)
        DispatchQueue.main.async { [weak self] in self?.finishRestore(fitPage: fitPage) }
    }

    private func finishRestore(fitPage: Bool) {
        guard !closed, restoration == .locating else { return }
        view.layoutIfNeeded()
        guard let target = view.document?.page(at: page - 1),
              view.visiblePages.contains(target), viewport() != nil else {
            // Do not overwrite the saved location with a transient first page.
            LocalTiming.report("PDF restore failed visibility check")
            restoration = .unavailable
            return
        }
        restoration = .ready
        LocalTiming.report("PDF restored visible page")
        scheduleSave()
        if let quote = openingExcerpt {
            openingExcerpt = nil
            locate(quote, remember: false)
        } else if fitPage {
            return
        } else if let region = initial.region {
            focusing = true
            inspect(page, navigate: false, point: initial.point, restoringRegion: region)
        } else if refocus {
            focusing = true
            inspect(page, navigate: true, point: initial.point)
        }
    }

    private var base: ReadingRegion {
        spread ? .full.inSpread(translated: translated) : .full
    }

    func viewport(relativeTo width: CGFloat? = nil) -> ReadingViewport? {
        guard let current = view.document?.page(at: page - 1) else { return nil }
        let frame = view.convert(current.bounds(for: .cropBox), from: current).standardized
        guard frame.width > 0, frame.height > 0, frame.intersects(view.bounds), view.bounds.width > 0 else { return nil }
        let center = PDFPoint(x: (view.bounds.midX - frame.minX) / frame.width,
                              y: (view.bounds.midY - frame.minY) / frame.height)
        return ReadingViewport(page: page, point: center, widthRatio: frame.width / (width ?? view.bounds.width),
                               region: focusing ? area : nil)
    }

    func location(in copy: PDFFile) -> ReadingViewport? {
        let here = viewport() ?? ReadingViewport(page: page)
        return copy.position(from: file, viewport: here, translated: spread ? translated : file.origin.kind == .monolingual)
    }

    private func position(at index: Int, region: ReadingRegion, point: PDFPoint? = nil,
                          widthRatio: Double? = nil, placement: ReadingLandmark.Placement? = nil) {
        guard let target = view.document?.page(at: index - 1), view.bounds.width > 0 else { return }
        let bounds = target.bounds(for: .cropBox)
        let rotated = target.rotation % 180 != 0
        let w = rotated ? bounds.height : bounds.width
        let h = rotated ? bounds.width : bounds.height
        guard w > 0 && h > 0 else { return }
        positioning = true
        defer { positioning = false }
        page = index
        let fit = view.bounds.width / w
        view.autoScales = false
        view.minScaleFactor = max(0.01, fit * (spread ? 0.98 : 0.92))
        view.maxScaleFactor = max(8, fit * ReadingViewport.maximumWidthRatio)
        let ratio = widthRatio ?? (1 / (region.right - region.x))
        view.scaleFactor = min(view.maxScaleFactor, max(view.minScaleFactor, fit * ratio))
        view.layoutIfNeeded()
        let scaled = view.convert(bounds, from: target).standardized
        let x = placement != nil ? region.x * scaled.width :
            point.map { $0.x * scaled.width - view.bounds.width / 2 } ?? region.x * scaled.width
        let relativeY: CGFloat = switch placement {
        case .upper: 0.14
        case .lower: 0.76
        case .middle, nil: 0.5
        }
        let y = point.map { $0.y * scaled.height - view.bounds.height * relativeY } ?? region.y * scaled.height
        let offset = CGPoint(x: scaled.minX + min(max(0, x), max(0, scaled.width - view.bounds.width)),
                             y: scaled.minY + max(0, y))
        let destination = PDFDestination(page: target, at: view.convert(offset, to: target))
        view.go(to: destination)
        scheduleSave()
    }

    func changePage() {
        guard !closed, !restoring, !positioning, let current = view.currentPage, let pdf = view.document else { return }
        let index = pdf.index(for: current)
        guard index >= 0 && index < pdf.pageCount, index + 1 != page else { return }
        page = index + 1
        if focusing { inspect(page, navigate: false) }
        scheduleSave()
    }

    func updateSelection() {
        if view.currentSelection == nil && matches.current == nil { view.highlightedSelections = nil }
        guard view.document?.allowsCopying == true else { selection = nil; return }
        let raw = view.currentSelection?.string?.trimmingCharacters(in: .whitespacesAndNewlines)
        selection = raw?.isEmpty == false ? raw : nil
    }

    func toggleColumns() {
        focusing.toggle()
        if focusing {
            inspect(page, navigate: true)
        } else {
            analysisTask?.cancel()
            analyzing = false
            let point = viewport()?.point.map { PDFPoint(x: (base.x + base.right) / 2, y: $0.y) }
            position(at: page, region: base, point: point)
        }
    }

    func flip() {
        guard spread else { return }
        let old = viewport() ?? ReadingViewport(page: page)
        clearSelection()
        translated.toggle()
        let next = old.mapped(to: page, fromSpread: true, toSpread: true, translated: translated)
        if focusing { inspect(page, navigate: true, point: next.point) }
        else { position(at: page, region: base, point: next.point, widthRatio: next.widthRatio) }
    }

    func move(_ step: Int) {
        if matches.current == nil { clearSelection() }
        if focusing, areas.indices.contains(area + step) {
            area += step
            position(at: page, region: areas[area])
        } else { turn(to: page + step, last: step < 0) }
    }

    private func turn(to index: Int, last: Bool) {
        guard index > 0 && index <= file.pages else { return }
        if focusing { inspect(index, navigate: true, last: last) }
        else { position(at: index, region: base) }
    }

    func jump(_ index: Int, landmark: ReadingLandmark? = nil) {
        guard index > 0 && index <= file.pages else { return }
        guard let here = viewport() else {
            issue = "当前阅读位置尚未就绪，请稍后再试。"
            return
        }
        trail.leave(here)
        endFind()
        guard let landmark, var heading = landmark.point else { turn(to: index, last: false); return }
        // Embedded outlines often refer to only one half. Follow the
        // user's current language without crossing into the other page.
        if spread, (heading.x >= 0.5) != translated {
            heading = PDFPoint(x: heading.x + (translated ? 0.5 : -0.5), y: heading.y)
        }
        // Bring a numbered expression into reading range. The layout
        // keeps spanning expressions intact and Back restores the old zoom.
        if landmark.kind == .equation { focusing = true }
        if focusing { inspect(index, navigate: true, point: heading, placement: landmark.placement) }
        else { position(at: index, region: base, point: heading, placement: landmark.placement) }
    }

    func followedReference(from here: ReadingViewport) {
        trail.leave(here)
        endFind()
        chrome = true
        scheduleSave()
    }

    func revisit(forward: Bool = false) {
        guard let here = viewport() else { return }
        let destination = forward ? trail.forward(from: here) : trail.back(from: here)
        guard let destination else { return }
        analysisTask?.cancel()
        analyzing = false
        endFind()
        focusing = destination.region != nil
        translated = spread && (destination.point?.x ?? 0) >= 0.5
        area = 0
        areas = [base]
        position(at: destination.page, region: base, point: destination.point, widthRatio: destination.widthRatio)
        if let region = destination.region {
            inspect(destination.page, navigate: false, point: destination.point, restoringRegion: region)
        }
    }

    private func inspect(_ index: Int, navigate: Bool, last: Bool = false, point: PDFPoint? = nil,
                         restoringRegion: Int? = nil, placement: ReadingLandmark.Placement? = nil) {
        analysisTask?.cancel()
        analyzing = true
        analysisTask = Task {
            defer { if !Task.isCancelled { analyzing = false } }
            do {
                let list = try await analysis.regions(index, spread: spread, translated: translated)
                try Task.checkCancellation()
                area = 0
                areas = list
                let target = point ?? (navigate ? nil : viewport()?.point)
                if let restoringRegion, list.indices.contains(restoringRegion) { area = restoringRegion }
                else if let target, let found = list.firstIndex(where: { $0.contains(target) }) { area = found }
                else if last { area = list.count - 1 }
                if navigate { position(at: index, region: list[area], point: point, placement: placement) }
            } catch { if !Task.isCancelled { issue = error.localizedDescription } }
        }
    }

    func locate(_ quote: PDFExcerpt, remember: Bool = true) {
        guard let target = quote.localPage(in: file) else { return }
        if remember, let here = viewport() { trail.leave(here) }
        analysisTask?.cancel()
        focusing = false
        translated = spread && quote.translated
        endFind()
        let focus = quote.point.map {
            PDFPoint(x: spread ? ($0.x + (quote.translated ? 1 : 0)) / 2 : $0.x, y: $0.y)
        }
        position(at: target, region: base, point: focus)
        analyzing = quote.side != .both
        guard analyzing else { return }
        analysisTask = Task {
            defer { if !Task.isCancelled { analyzing = false } }
            do {
                let ranges = try await analysis.excerptMatches(quote.text, index: target)
                guard !Task.isCancelled, page == target else { return }
                guard let sheet = view.document?.page(at: target - 1) else { throw PDFError.mapping }
                let hits = ranges.compactMap { range -> (NSRange, PDFPoint)? in
                    guard let mark = sheet.selection(for: range),
                          let spot = centre(of: mark, on: sheet, right: quote.translated) else { return nil }
                    return (range, spot)
                }
                guard let index = try quote.uniqueMatch(hits.map(\.1)) else {
                    issue = "已打开" + quote.label + "。没有找到唯一匹配，请核对文件版本、页码和选文。"
                    return
                }
                try await highlight(hits[index].0, on: target)
            } catch { if !Task.isCancelled { issue = error.localizedDescription } }
        }
    }

    func endFind() {
        if matches.current != nil {
            analysisTask?.cancel()
            analyzing = false
            matches.current = nil
        }
        clearSelection()
    }

    private func clearSelection() {
        view.highlightedSelections = nil
        view.clearSelection()
        selection = nil
    }

    func showMatch(_ index: Int) {
        guard matches.hits.indices.contains(index) else { return }
        if matches.current == nil, let here = viewport() { trail.leave(here) }
        let hit = matches.hits[index]
        analysisTask?.cancel()
        clearSelection()
        matches.current = index
        analyzing = true
        analysisTask = Task {
            defer { if !Task.isCancelled { analyzing = false } }
            do {
                try await highlight(hit.range, on: hit.page)
            } catch { if !Task.isCancelled { issue = error.localizedDescription } }
        }
    }

    private func highlight(_ range: NSRange, on target: Int) async throws {
        guard let current = view.document?.page(at: target - 1), NSMaxRange(range) <= current.numberOfCharacters,
              let mark = current.selection(for: range) else { throw PDFError.mapping }
        let bounds = view.convert(current.bounds(for: .cropBox), from: current).standardized
        let match = view.convert(mark.bounds(for: current), from: current).standardized
        guard bounds.width > 0, bounds.height > 0, bounds.intersects(match) else { throw PDFError.mapping }
        let focus = PDFPoint(x: (match.midX - bounds.minX) / bounds.width,
                             y: (match.midY - bounds.minY) / bounds.height)
        let lines = mark.selectionsByLine()
        let marks = lines.isEmpty ? [mark] : lines
        let heights = marks.map { view.convert($0.bounds(for: current), from: current).standardized.height }
            .filter { $0.isFinite && $0 > 0 }.sorted()
        let right = spread && focus.x >= 0.5
        let list = try await analysis.regions(target, spread: spread, translated: right)
        try Task.checkCancellation()
        translated = right
        // Keep a wrapped match and its surrounding lines readable. A match
        // straddling the gutter must not be split, even if its centre fits.
        let start = (match.minX - bounds.minX) / bounds.width
        let end = (match.maxX - bounds.minX) / bounds.width
        let column = list.firstIndex {
            ($0.part == .left || $0.part == .right) && $0.contains(focus) && $0.x <= start && $0.right >= end
        }
        focusing = column != nil
        areas = list
        area = column ?? 0
        let region = column.map { list[$0] } ?? base.framing(
            match, on: bounds, viewport: view.bounds.size,
            lineHeight: heights.isEmpty ? match.height : heights[heights.count / 2],
            preferred: UIFont.preferredFont(forTextStyle: .body, compatibleWith: view.traitCollection).lineHeight
        )
        let center = PDFPoint(x: (region.x + region.right) / 2, y: focus.y)
        position(at: target, region: region, point: center)
        // On iOS the current selection can still supply the correct excerpt
        // without drawing any visible fill. Keep the search marks separate,
        // with individual line bounds for hyphenated words. No PDF mutation.
        view.setCurrentSelection(mark, animate: false)
        for line in marks { line.color = UIColor.systemYellow.withAlphaComponent(0.56) }
        view.highlightedSelections = marks
        updateSelection()
    }

    // Convert through PDFView so crop offsets, rotation, zoom and the current
    // scroll origin cancel out. Coordinates belong to one printed side.
    private func centre(of mark: PDFSelection, on sheet: PDFPage, right: Bool) -> PDFPoint? {
        let page = view.convert(sheet.bounds(for: .cropBox), from: sheet).standardized
        let rect = view.convert(mark.bounds(for: sheet), from: sheet).standardized
        guard page.width > 0, page.height > 0, !rect.isEmpty, page.intersects(rect) else { return nil }
        if spread && (right ? rect.minX < page.midX : rect.maxX > page.midX) { return nil }
        let x = (rect.midX - page.minX) / page.width
        return PDFPoint(x: spread ? x * 2 - (right ? 1 : 0) : x, y: (rect.midY - page.minY) / page.height)
    }

    func excerpt() async -> Bool {
        guard let card, let selection else { return false }
        do {
            guard let mark = view.currentSelection, let first = mark.pages.first,
                  mark.string?.trimmingCharacters(in: .whitespacesAndNewlines) == selection,
                  let index = view.document?.index(for: first), (0..<file.pages).contains(index) else { return false }
            var right = file.origin.kind == .monolingual
            if spread {
                var sides = Set<Bool>()
                for selectedPage in mark.pages {
                    let pageRect = view.convert(selectedPage.bounds(for: .cropBox), from: selectedPage).standardized
                    let rect = view.convert(mark.bounds(for: selectedPage), from: selectedPage).standardized
                    if rect.minX < pageRect.midX { sides.insert(false) }
                    if rect.maxX > pageRect.midX { sides.insert(true) }
                }
                guard sides.count == 1, let side = sides.first else {
                    issue = "选文同时跨越原文和译文，请分别摘录。"
                    return false
                }
                right = side
            }
            let point = centre(of: mark, on: first, right: right)
            let text = try PDFExcerpt.passage(selection, in: file, page: file.sourcePage(for: index + 1),
                                              translated: right, point: point)
            try await workspace.appendExcerpt(text, to: card)
            endFind()
            return true
        } catch {
            issue = error.localizedDescription
            return false
        }
    }

    /// A horizontal drag can change the visible column or language without
    /// changing PDFKit's current page. Never snap a manual pan back into place.
    private func followPan() {
        guard spread || focusing, !restoring, !positioning, !analyzing, let here = viewport() else { return }
        if spread, let side = here.translatedHalf, side != translated {
            translated = side
            if focusing {
                area = 0
                areas = [base]
                inspect(page, navigate: false, point: here.point)
            }
        } else if focusing, let next = here.centeredRegion(in: areas), next != area {
            area = next
        }
    }

    func scheduleSave(afterPan: Bool = false) {
        guard !closed else { return }
        saveTask?.cancel()
        if afterPan { followPan() }
        saveTask = Task { [weak self] in
            do { try await Task.sleep(for: .milliseconds(750)) } catch { return }
            // Account for deceleration, even if history is disabled.
            if afterPan { self?.followPan() }
            self?.save()
        }
    }

    func save() {
        guard !closed, workspace.tracking, !restoring, !positioning, let here = viewport() else { return }
        persist(here)
    }

    private func persist(_ here: ReadingViewport) {
        if let recent = saving ?? lastSaved, recent.near(here) { return }
        let stamp = max(workspace.now, lastWrite + 1)
        lastWrite = stamp
        saving = here
        Task {
            defer { if lastWrite == stamp { saving = nil } }
            do {
                try await workspace.saveReading(file, viewport: here, stamp: stamp, card: card)
                if lastWrite == stamp { lastSaved = here }
            } catch { workspace.handle(error) }
        }
    }

    func close() {
        guard !closed else { return }
        // PDFKit can emit scale and page changes while removing the old
        // surface. A closed edition may never supersede the active one.
        closed = true
        saveTask?.cancel()
        if workspace.tracking && !restoring {
            if let here = viewport() { persist(here) }
            else if (saving ?? lastSaved)?.page != page {
                persist(page == initial.page ? initial : ReadingViewport(page: page))
            }
        }
        matches.close()
        analysisTask?.cancel()
    }
}
