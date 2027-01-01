import UIKit
import SwiftUI
import PapersCore
import CoreText

struct ArticleDisplayMenu: View {
    @AppStorage("article.serif") private var serif = true
    @AppStorage("article.scale") private var size = 0
    @AppStorage("article.spacious") private var spacious = false
    @AppStorage("article.math") private var math = true

    var body: some View {
        Menu("阅读外观", systemImage: "textformat.size") {
            Picker("阅读字号", selection: $size) {
                Text("系统字号").tag(0)
                Text("稍大").tag(1)
                Text("大号").tag(2)
            }
            Toggle("英文衬线字体", isOn: $serif)
            Toggle("宽松行距", isOn: $spacious)
            Toggle("公式与行内样式", isOn: $math)
                .accessibilityIdentifier("typesetMath")
        }
        .accessibilityIdentifier("articleDisplay")
    }
}

/// Keep TextKit selection and system actions. Each successfully laid-out
/// formula occupies one attachment. Copy and excerpts recover its exact source.
struct ResearchText: View {
    let text: String
    var translated = false
    var matches: [SearchMatch] = []
    var annotate: (@MainActor (String) -> Void)? = nil
    private let note: MathText?
    @State private var formula: FormulaSelection?

    init(text: String, translated: Bool = false, matches: [SearchMatch] = [],
         annotate: (@MainActor (String) -> Void)? = nil) {
        self.text = text
        self.translated = translated
        self.matches = matches
        self.annotate = annotate
        note = nil
    }

    init(note: MathText) {
        text = note.source
        self.note = note
    }

    var body: some View {
        SelectableParagraph(text: text, translated: translated, matches: matches, annotate: annotate, note: note) {
            formula = $0
        }
        .sheet(item: $formula) { FormulaReader(start: $0, annotate: annotate) }
        .onChange(of: text) { formula = nil }
    }
}

private struct SelectableParagraph: UIViewRepresentable {
    let text: String
    let translated: Bool
    let matches: [SearchMatch]
    let annotate: (@MainActor (String) -> Void)?
    let note: MathText?
    let inspect: @MainActor (FormulaSelection) -> Void
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.colorScheme) private var scheme
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @AppStorage("article.serif") private var serif = true
    @AppStorage("article.scale") private var size = 0
    @AppStorage("article.spacious") private var spacious = false
    @AppStorage("article.math") private var math = true

    @MainActor final class TextView: UITextView {
        var projection: MathText.Projection?
        var document: MathText?
        var allowsFormulaTap = false
        private var rotorSpan: NSRange?

        private func textRange(for span: NSRange) -> UITextRange? {
            guard let start = position(from: beginningOfDocument, offset: span.location),
                  let end = position(from: start, offset: span.length) else { return nil }
            return textRange(from: start, to: end)
        }

        func installFormulaRotor(_ literal: MathText?, keepFocus: Bool) {
            if !keepFocus || literal == nil { rotorSpan = nil }
            guard let literal, !literal.formulas.isEmpty else {
                accessibilityCustomRotors = nil
                return
            }
            accessibilityCustomRotors = [UIAccessibilityCustomRotor(name: "数学公式") { [weak self] search in
                guard let self, let document,
                      document.source.utf8.elementsEqual(literal.source.utf8) else { return nil }
                let item = search.currentItem
                var focus: NSRange?
                if item.targetElement === self, let range = item.targetRange {
                    let visible = NSRange(location: offset(from: beginningOfDocument, to: range.start),
                                          length: offset(from: range.start, to: range.end))
                    focus = projection?.originalRange(visible) ?? visible
                }
                guard let span = literal.formulaRange(relativeTo: focus, forward: search.searchDirection == .next),
                      let target = textRange(for: projection?.visibleRange(span) ?? span) else { return nil }
                rotorSpan = span
                return UIAccessibilityCustomRotorItemResult(targetElement: self, targetRange: target)
            }]
        }

        func formulaForBrowsing() -> FormulaSelection? {
            guard let document, !document.formulas.isEmpty else { return nil }
            if let rotorSpan, let index = document.formulaIndex(intersecting: rotorSpan) {
                return FormulaSelection(document: document, index: index)
            }
            if selectedRanges.count == 1, let range = selectedRanges.first,
               let selected = formula(in: range) { return selected }
            return FormulaSelection(document: document, index: 0)
        }

        /// A nearest insertion point can belong to either side of a large
        /// attachment. Ask TextKit for the actual printed bounds instead.
        func formula(at point: CGPoint) -> (selection: FormulaSelection, rect: CGRect)? {
            guard let document, bounds.contains(point) else { return nil }
            // Include literal expressions that wrapped because they did
            // not fit inline. Never make a rectangle across multiple lines.
            for (index, item) in document.formulas.prefix(FormulaLayout.inlineLimit).enumerated() {
                let visible = projection?.visibleRange(item.range) ?? item.range
                guard let glyph = textRange(for: visible) else { continue }
                if visible.length == 1 {
                    let rect = firstRect(for: glyph)
                    if rect.contains(point) { return (FormulaSelection(document: document, index: index), rect) }
                } else if let hit = selectionRects(for: glyph).first(where: { $0.rect.contains(point) }) {
                    return (FormulaSelection(document: document, index: index), hit.rect)
                }
            }
            return nil
        }

        func formula(in range: NSRange) -> FormulaSelection? {
            guard let document else { return nil }
            let raw = projection?.originalRange(range) ?? range
            guard let index = document.formulaIndex(intersecting: raw) else { return nil }
            return FormulaSelection(document: document, index: index)
        }

        func passage(_ ranges: [NSRange]) -> String? {
            let selections = ranges.filter { $0.length > 0 }
            let parts = selections.compactMap { range -> String? in
                if let projection { return projection.quote(range) }
                return MathText.excerpt(range, in: text)
            }
            guard parts.count == selections.count, !parts.isEmpty else { return nil }
            return parts.joined(separator: "\n…\n")
        }

        override func copy(_ sender: Any?) {
            guard let projection, selectedRanges.contains(where: {
                projection.originalRange($0)?.length != $0.length
            }) else {
                super.copy(sender)
                return
            }
            if let source = passage(selectedRanges) { UIPasteboard.general.string = source }
        }
    }

    @MainActor final class Coordinator: NSObject, UITextViewDelegate, UIGestureRecognizerDelegate,
                                        @MainActor UIEditMenuInteractionDelegate {
        var annotate: (@MainActor (String) -> Void)?
        var inspect: @MainActor (FormulaSelection) -> Void
        var last: Layout?
        private lazy var formulaMenu = UIEditMenuInteraction(delegate: self)

        init(_ paragraph: SelectableParagraph) {
            annotate = paragraph.annotate
            inspect = paragraph.inspect
        }

        func install(on view: TextView) {
            view.delegate = self
            view.addInteraction(formulaMenu)
            let tap = UITapGestureRecognizer(target: self, action: #selector(showFormula(_:)))
            tap.cancelsTouchesInView = false
            tap.delegate = self
            view.addGestureRecognizer(tap)
        }

        func gestureRecognizer(_ gesture: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool {
            true
        }

        func gestureRecognizer(_ gesture: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
            guard let view = gesture.view as? TextView, view.allowsFormulaTap else { return false }
            return !view.selectedRanges.contains { $0.length > 0 }
        }

        // TextKit does not reliably dispatch a UITextItem primary action
        // for a bitmap attachment in a non-editable text view. Leave long
        // presses, drag selection, scrolling and taps on prose to UIKit.
        @objc private func showFormula(_ tap: UITapGestureRecognizer) {
            guard let view = tap.view as? TextView, tap.state == .ended else { return }
            let point = tap.location(in: view)
            guard view.formula(at: point) != nil else { return }
            formulaMenu.presentEditMenu(with: UIEditMenuConfiguration(identifier: nil, sourcePoint: point))
        }

        func editMenuInteraction(_ interaction: UIEditMenuInteraction,
                                 targetRectFor configuration: UIEditMenuConfiguration) -> CGRect {
            (interaction.view as? TextView)?.formula(at: configuration.sourcePoint)?.rect ?? .null
        }

        private func excerpt(_ quote: String, in textView: UITextView) -> UIAction {
            UIAction(title: "摘录到笔记", image: UIImage(systemName: "text.quote")) { [weak self, weak textView] _ in
                self?.annotate?(quote)
                textView?.selectedTextRange = nil
            }
        }

        private func inspectAction(_ selection: FormulaSelection) -> UIAction {
            UIAction(title: "查看公式", image: UIImage(systemName: "plus.magnifyingglass")) { [weak self] _ in
                self?.inspect(selection)
            }
        }

        func editMenuInteraction(_ interaction: UIEditMenuInteraction, menuFor configuration: UIEditMenuConfiguration,
                                 suggestedActions: [UIMenuElement]) -> UIMenu? {
            guard let textView = interaction.view as? TextView,
                  let selection = textView.formula(at: configuration.sourcePoint)?.selection else { return nil }
            let copy = UIAction(title: "复制公式原文", image: UIImage(systemName: "doc.on.doc")) { _ in
                UIPasteboard.general.string = selection.literal
            }
            var actions: [UIMenuElement] = [inspectAction(selection), copy]
            if annotate != nil { actions.append(excerpt(selection.literal, in: textView)) }
            return UIMenu(children: actions)
        }

        func textView(_ textView: UITextView, editMenuForTextInRanges ranges: [NSValue],
                      suggestedActions: [UIMenuElement]) -> UIMenu? {
            guard let paragraph = textView as? TextView,
                  let quote = paragraph.passage(ranges.map(\.rangeValue)),
                  !quote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
            var actions: [UIMenuElement] = []
            if annotate != nil { actions.append(excerpt(quote, in: textView)) }
            if ranges.count == 1, let formula = paragraph.formula(in: ranges[0].rangeValue) {
                actions.append(inspectAction(formula))
            }
            return UIMenu(children: actions + suggestedActions)
        }
    }

    struct Layout: Equatable {
        let text: String
        let typeSize: DynamicTypeSize
        let size: Int
        let serif, spacious, translated, voiceOver, math: Bool
        let matches: [SearchMatch]
        let width: CGFloat
        let scheme: ColorScheme
    }

    func makeCoordinator() -> Coordinator { Coordinator(self) }
    func makeUIView(context: Context) -> TextView {
        let view = TextView(usingTextLayoutManager: true)
        view.backgroundColor = .clear
        view.textContainerInset = .zero
        view.textContainer.lineFragmentPadding = 0
        view.isEditable = false
        view.isSelectable = true
        view.isScrollEnabled = false
        view.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        context.coordinator.install(on: view)
        return view
    }

    func sizeThatFits(_ proposal: ProposedViewSize, uiView: TextView, context: Context) -> CGSize? {
        guard let width = proposal.width, width.isFinite, width > 0 else { return nil }
        render(uiView, width: width, coordinator: context.coordinator)
        let size = uiView.sizeThatFits(CGSize(width: width, height: .greatestFiniteMagnitude))
        return CGSize(width: width, height: ceil(size.height))
    }

    func updateUIView(_ view: TextView, context: Context) {
        context.coordinator.annotate = annotate
        context.coordinator.inspect = inspect
        render(view, width: view.bounds.width, coordinator: context.coordinator)
    }

    private func render(_ view: TextView, width: CGFloat, coordinator: Coordinator) {
        // With VoiceOver, retain all operators as navigable text. Ordinary
        // prose still flows without reading font commands aloud.
        let available = math && !voiceOver && width.isFinite ? max(0, floor(width)) : 0
        let layout = Layout(text: text, typeSize: typeSize, size: size, serif: serif && !translated,
                            spacious: spacious, translated: translated, voiceOver: voiceOver, math: math, matches: matches,
                            width: available, scheme: scheme)
        guard coordinator.last != layout || coordinator.last?.text.utf8.elementsEqual(text.utf8) != true else { return }
        let recommended = UIFont.preferredFont(forTextStyle: .body, compatibleWith: view.traitCollection)
        let descriptor = layout.serif ? recommended.fontDescriptor.withDesign(.serif) : nil
        let font = UIFont(descriptor: descriptor ?? recommended.fontDescriptor,
                          size: recommended.pointSize * (size == 2 ? 1.35 : size == 1 ? 1.16 : 1))
        let style = NSMutableParagraphStyle()
        style.lineSpacing = font.pointSize * (spacious ? 0.54 : translated ? 0.36 : 0.28)
        style.paragraphSpacing = font.pointSize * 0.5
        let value = NSMutableAttributedString(string: text, attributes: [
            .font: font, .foregroundColor: UIColor.label, .paragraphStyle: style
        ])
        let sameSource = coordinator.last?.text.utf8.elementsEqual(text.utf8) == true
        let parsed = sameSource ? view.document : note ?? (try? MathText(text))
        let selected: [NSRange] = sameSource ? view.selectedRanges.compactMap { range in
            guard range.length > 0 else { return nil }
            if let previous = view.projection { return previous.originalRange(range) }
            let length = text.utf16.count
            guard range.location >= 0, range.location <= length,
                  range.length <= length - range.location else { return nil }
            return range
        } : []
        if voiceOver, let parsed {
            // Operators and delimiters are significant in LaTeX. Leave
            // punctuation settings untouched for the surrounding prose.
            for formula in parsed.formulas {
                value.addAttribute(.accessibilitySpeechPunctuation, value: true, range: formula.range)
            }
        }
        let scalars = text.unicodeScalars
        let evidence = matches.compactMap { match -> NSRange? in
            guard match.field == "abstract", let lower = match.start, let upper = match.end,
                  lower >= 0, upper > lower, upper <= scalars.count else { return nil }
            let a = scalars.index(scalars.startIndex, offsetBy: lower)
            let b = scalars.index(a, offsetBy: upper - lower)
            return NSRange(a..<b, in: text)
        }
        let projection = typeset(parsed, into: value, font: font, style: style, width: available,
                                 traits: view.traitCollection, preserving: selected,
                                 evidence: evidence, previous: sameSource ? view.projection : nil)
        for raw in evidence {
            let range = projection?.visibleRange(raw) ?? raw
            value.addAttributes([.backgroundColor: UIColor.systemYellow.withAlphaComponent(0.29),
                                 .underlineStyle: NSUnderlineStyle.single.rawValue,
                                 .underlineColor: UIColor.secondaryLabel], range: range)
        }
        view.projection = projection
        view.document = parsed
        view.allowsFormulaTap = available > 0 && parsed?.formulas.isEmpty == false
        view.attributedText = value
        view.installFormulaRotor(voiceOver ? parsed : nil, keepFocus: sameSource)
        view.accessibilityCustomActions = nil
        if let parsed, !parsed.formulas.isEmpty {
            view.accessibilityCustomActions = [UIAccessibilityCustomAction(name: "浏览公式") { [weak coordinator, weak view] _ in
                guard let coordinator, let selection = view?.formulaForBrowsing() else { return false }
                coordinator.inspect(selection)
                return true
            }]
        }
        if !selected.isEmpty {
            view.selectedRanges = selected.map { projection?.visibleRange($0) ?? $0 }
        }
        if note != nil {
            view.accessibilityIdentifier = projection == nil ? "notePreview" : "typesetNote"
        } else {
            view.accessibilityIdentifier = translated ? "translatedAbstract" : projection == nil ? "abstract" : "typesetAbstract"
        }
        coordinator.last = layout
    }

    private func typeset(_ parsed: MathText?, into value: NSMutableAttributedString, font: UIFont, style: NSParagraphStyle,
                         width: CGFloat, traits: UITraitCollection, preserving selections: [NSRange],
                         evidence: [NSRange], previous: MathText.Projection?) -> MathText.Projection? {
        guard math, let parsed, !parsed.formulas.isEmpty || !parsed.prose.isEmpty else { return nil }
        let color = UIColor.label.resolvedColor(with: traits)
        let scale = UIGraphicsImageRendererFormat(for: traits).scale
        var rendered = IndexSet()
        var replacements: [(NSRange, NSAttributedString)] = []
        let prose = parsed.proseCandidates(preserving: selections, matches: evidence, previous: previous)
        for index in prose {
            let group = parsed.prose[index]
            let line = NSMutableAttributedString(string: "")
            for part in group.pieces {
                let run = NSMutableAttributedString(attributedString: value.attributedSubstring(from: part.range))
                let span = NSRange(location: 0, length: run.length)
                run.addAttribute(.font, value: styled(font, part.styles), range: span)
                if part.styles.contains(.underline) {
                    run.addAttribute(.underlineStyle, value: NSUnderlineStyle.single.rawValue, range: span)
                }
                line.append(run)
            }
            replacements.append((group.range, line))
        }
        // Bound bitmap memory for very large text and model-generated input.
        var paragraph = FormulaLayout.Paragraph(pointSize: font.pointSize, color: color, available: width, scale: scale)
        let candidates = parsed.attachmentCandidates(limit: width > 0 ? FormulaLayout.inlineLimit : 0,
                                                    preserving: selections)
        for index in candidates.reversed() {
            let formula = parsed.formulas[index]
            guard let raster = paragraph.raster(formula.latex, display: formula.display) else { continue }
            let attachment = NSTextAttachment()
            attachment.image = raster.image
            attachment.bounds = CGRect(origin: CGPoint(x: 0, y: -raster.descent), size: raster.size)
            attachment.accessibilityLabel = formula.literal
            let glyph = NSMutableAttributedString(attributedString: NSAttributedString(attachment: attachment))
            glyph.addAttributes([.font: font, .paragraphStyle: style],
                                range: NSRange(location: 0, length: glyph.length))
            replacements.append((formula.range, glyph))
            rendered.insert(index)
        }
        guard !replacements.isEmpty else { return nil }
        for (range, replacement) in replacements.sorted(by: { $0.0.location > $1.0.location }) {
            value.replaceCharacters(in: range, with: replacement)
        }
        return parsed.projection(attachments: rendered, prose: prose)
    }

    private func styled(_ font: UIFont, _ styles: [MathText.Prose.Style]) -> UIFont {
        guard !styles.isEmpty else { return font }
        var descriptor = font.fontDescriptor
        var traits = descriptor.symbolicTraits
        for style in styles {
            switch style {
            case .textbf: traits.insert(.traitBold)
            case .emph, .textit: traits.insert(.traitItalic)
            case .texttt: descriptor = descriptor.withDesign(.monospaced) ?? descriptor
            case .textrm: descriptor = descriptor.withDesign(.serif) ?? descriptor
            case .textsf: descriptor = descriptor.withDesign(.default) ?? descriptor
            case .textsc:
                // Request small caps without rewriting the selectable string.
                let feature: [UIFontDescriptor.FeatureKey: Int] = [
                    .type: Int(kLowerCaseType), .selector: Int(kLowerCaseSmallCapsSelector)
                ]
                descriptor = descriptor.addingAttributes([.featureSettings: [feature]])
            case .text, .mbox, .underline: break
            }
        }
        return UIFont(descriptor: descriptor.withSymbolicTraits(traits) ?? descriptor, size: font.pointSize)
    }
}
