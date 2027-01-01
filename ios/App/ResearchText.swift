import UIKit
import SwiftUI
import PapersCore

struct ArticleDisplayMenu: View {
    @AppStorage("article.serif") private var serif = true
    @AppStorage("article.scale") private var size = 0
    @AppStorage("article.spacious") private var spacious = false
    @AppStorage("article.math") private var math = true

    var body: some View {
        Menu("阅读外观", systemImage: "textformat.size") {
            Picker("摘要字号", selection: $size) {
                Text("系统字号").tag(0)
                Text("稍大").tag(1)
                Text("大号").tag(2)
            }
            Toggle("英文衬线字体", isOn: $serif)
            Toggle("宽松行距", isOn: $spacious)
            Toggle("数学排版", isOn: $math)
                .accessibilityIdentifier("typesetMath")
        }
        .accessibilityIdentifier("articleDisplay")
    }
}

/// Keep TextKit selection and system actions. Each successfully laid-out
/// formula occupies one attachment. Copy and excerpts recover its exact source.
struct ResearchText: UIViewRepresentable {
    let text: String
    var translated = false
    var matches: [SearchMatch] = []
    let annotate: @MainActor (String) -> Void
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.colorScheme) private var scheme
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @AppStorage("article.serif") private var serif = true
    @AppStorage("article.scale") private var size = 0
    @AppStorage("article.spacious") private var spacious = false
    @AppStorage("article.math") private var math = true

    @MainActor final class TextView: UITextView {
        var projection: MathText.Projection?

        private func textRange(for span: NSRange) -> UITextRange? {
            guard let start = position(from: beginningOfDocument, offset: span.location),
                  let end = position(from: start, offset: span.length) else { return nil }
            return textRange(from: start, to: end)
        }

        func installFormulaRotor(_ literal: MathText?) {
            guard let literal, !literal.formulas.isEmpty else {
                accessibilityCustomRotors = nil
                return
            }
            accessibilityCustomRotors = [UIAccessibilityCustomRotor(name: "数学公式") { [weak self] search in
                guard let self, projection == nil, let body = text,
                      body.utf8.elementsEqual(literal.source.utf8) else { return nil }
                let item = search.currentItem
                var focus: NSRange?
                if item.targetElement === self, let range = item.targetRange {
                    focus = NSRange(location: offset(from: beginningOfDocument, to: range.start),
                                    length: offset(from: range.start, to: range.end))
                }
                guard let span = literal.formulaRange(relativeTo: focus, forward: search.searchDirection == .next),
                      let target = textRange(for: span) else { return nil }
                return UIAccessibilityCustomRotorItemResult(targetElement: self, targetRange: target)
            }]
        }

        /// A nearest insertion point can belong to either side of a large
        /// attachment. Ask TextKit for the actual printed bounds instead.
        func formula(at point: CGPoint) -> (source: String, rect: CGRect)? {
            guard let projection, bounds.contains(point), let body = attributedText else { return nil }
            var hit: (String, CGRect)?
            body.enumerateAttribute(.attachment, in: NSRange(location: 0, length: body.length)) { item, range, stop in
                guard item is NSTextAttachment, range.length == 1, let glyph = textRange(for: range) else { return }
                let rect = firstRect(for: glyph)
                guard rect.contains(point), let source = projection.formulaSource(at: range) else { return }
                hit = (source, rect)
                stop.pointee = true
            }
            return hit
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
        var annotate: @MainActor (String) -> Void
        var last: Layout?
        private lazy var formulaMenu = UIEditMenuInteraction(delegate: self)

        init(_ annotate: @escaping @MainActor (String) -> Void) { self.annotate = annotate }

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
            guard let view = gesture.view as? TextView, view.projection != nil else { return false }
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
                self?.annotate(quote)
                textView?.selectedTextRange = nil
            }
        }

        func editMenuInteraction(_ interaction: UIEditMenuInteraction, menuFor configuration: UIEditMenuConfiguration,
                                 suggestedActions: [UIMenuElement]) -> UIMenu? {
            guard let textView = interaction.view as? TextView,
                  let source = textView.formula(at: configuration.sourcePoint)?.source else { return nil }
            let copy = UIAction(title: "复制公式原文", image: UIImage(systemName: "doc.on.doc")) { _ in
                UIPasteboard.general.string = source
            }
            return UIMenu(children: [copy, excerpt(source, in: textView)])
        }

        func textView(_ textView: UITextView, editMenuForTextInRanges ranges: [NSValue],
                      suggestedActions: [UIMenuElement]) -> UIMenu? {
            guard let quote = (textView as? TextView)?.passage(ranges.map(\.rangeValue)),
                  !quote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
            return UIMenu(children: [excerpt(quote, in: textView)] + suggestedActions)
        }
    }

    struct Layout: Equatable {
        let text: String
        let typeSize: DynamicTypeSize
        let size: Int
        let serif, spacious, translated, voiceOver: Bool
        let matches: [SearchMatch]
        let width: CGFloat
        let scheme: ColorScheme
    }

    func makeCoordinator() -> Coordinator { Coordinator(annotate) }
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
        render(view, width: view.bounds.width, coordinator: context.coordinator)
    }

    private func render(_ view: TextView, width: CGFloat, coordinator: Coordinator) {
        // Keep the complete, navigable string when a screen reader is active.
        let available = math && !voiceOver && width.isFinite ? max(0, floor(width)) : 0
        let layout = Layout(text: text, typeSize: typeSize, size: size, serif: serif && !translated,
                            spacious: spacious, translated: translated, voiceOver: voiceOver, matches: matches,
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
        let parsed = (available > 0 || voiceOver) ? try? MathText(text) : nil
        if voiceOver, let parsed {
            // Operators and delimiters are significant in LaTeX. Leave
            // punctuation settings untouched for the surrounding prose.
            for formula in parsed.formulas {
                value.addAttribute(.accessibilitySpeechPunctuation, value: true, range: formula.range)
            }
        }
        let projection = typeset(parsed, into: value, font: font, style: style, width: available, traits: view.traitCollection)
        let scalars = text.unicodeScalars
        for match in matches where match.field == "abstract" {
            guard let lower = match.start, let upper = match.end, lower >= 0, upper > lower, upper <= scalars.count else { continue }
            let a = scalars.index(scalars.startIndex, offsetBy: lower)
            let b = scalars.index(a, offsetBy: upper - lower)
            let raw = NSRange(a..<b, in: text)
            let range = projection?.visibleRange(raw) ?? raw
            value.addAttributes([.backgroundColor: UIColor.systemYellow.withAlphaComponent(0.29),
                                 .underlineStyle: NSUnderlineStyle.single.rawValue,
                                 .underlineColor: UIColor.secondaryLabel], range: range)
        }
        let selected = coordinator.last?.text.utf8.elementsEqual(text.utf8) == true
            ? view.selectedRanges.filter { $0.length > 0 }.map { view.projection?.originalRange($0) ?? $0 } : []
        view.projection = projection
        view.attributedText = value
        view.installFormulaRotor(voiceOver ? parsed : nil)
        if !selected.isEmpty {
            view.selectedRanges = selected.map { projection?.visibleRange($0) ?? $0 }
        }
        view.accessibilityIdentifier = translated ? "translatedAbstract" : projection == nil ? "abstract" : "typesetAbstract"
        coordinator.last = layout
    }

    private func typeset(_ parsed: MathText?, into value: NSMutableAttributedString, font: UIFont, style: NSParagraphStyle,
                         width: CGFloat, traits: UITraitCollection) -> MathText.Projection? {
        guard width > 0, let parsed, !parsed.formulas.isEmpty else { return nil }
        let color = UIColor.label.resolvedColor(with: traits)
        let format = UIGraphicsImageRendererFormat(for: traits)
        var rendered = IndexSet()
        // Bound bitmap memory for very large text and model-generated input.
        var pixels: CGFloat = 3_000_000
        for (index, formula) in parsed.formulas.prefix(48).enumerated().reversed() {
            guard let formulaLayout = FormulaLayout(formula.latex, display: formula.display,
                                                   pointSize: font.pointSize, color: color, available: width) else { continue }
            let size = formulaLayout.size
            let area = size.width * size.height * format.scale * format.scale
            guard area <= pixels else { continue }
            let attachment = NSTextAttachment()
            attachment.image = UIGraphicsImageRenderer(size: size, format: format).image { context in
                context.cgContext.translateBy(x: 0, y: size.height)
                context.cgContext.scaleBy(x: 1, y: -1)
                formulaLayout.line.draw(context.cgContext)
            }
            attachment.bounds = CGRect(origin: CGPoint(x: 0, y: -formulaLayout.descent), size: size)
            attachment.accessibilityLabel = (text as NSString).substring(with: formula.range)
            let glyph = NSMutableAttributedString(attributedString: NSAttributedString(attachment: attachment))
            glyph.addAttributes([.font: font, .paragraphStyle: style],
                                range: NSRange(location: 0, length: glyph.length))
            value.replaceCharacters(in: formula.range, with: glyph)
            pixels -= area
            rendered.insert(index)
        }
        return rendered.isEmpty ? nil : parsed.projection(attachments: rendered)
    }
}
