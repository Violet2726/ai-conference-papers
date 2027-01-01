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

        func passage(_ ranges: [NSRange]) -> String? {
            let selections = ranges.filter { $0.length > 0 }
            let parts = selections.compactMap { range -> String? in
                if let projection { return projection.quote(range) }
                guard let span = Range(range, in: text) else { return nil }
                return String(text[span])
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

    @MainActor final class Coordinator: NSObject, UITextViewDelegate {
        var annotate: @MainActor (String) -> Void
        var last: Layout?

        init(_ annotate: @escaping @MainActor (String) -> Void) { self.annotate = annotate }

        func textView(_ textView: UITextView, editMenuForTextInRanges ranges: [NSValue],
                      suggestedActions: [UIMenuElement]) -> UIMenu? {
            guard let quote = (textView as? TextView)?.passage(ranges.map(\.rangeValue)),
                  !quote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
            let excerpt = UIAction(title: "摘录到笔记", image: UIImage(systemName: "text.quote")) { [weak self, weak textView] _ in
                self?.annotate(quote)
                textView?.selectedTextRange = nil
            }
            return UIMenu(children: [excerpt] + suggestedActions)
        }
    }

    struct Layout: Equatable {
        let text: String
        let typeSize: DynamicTypeSize
        let size: Int
        let serif, spacious, translated: Bool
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
        view.delegate = context.coordinator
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
                            spacious: spacious, translated: translated, matches: matches,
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
        let projection = typeset(value, font: font, style: style, width: available, traits: view.traitCollection)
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
        if !selected.isEmpty {
            view.selectedRanges = selected.map { projection?.visibleRange($0) ?? $0 }
        }
        view.accessibilityIdentifier = translated ? "translatedAbstract" : projection == nil ? "abstract" : "typesetAbstract"
        coordinator.last = layout
    }

    private func typeset(_ value: NSMutableAttributedString, font: UIFont, style: NSParagraphStyle,
                         width: CGFloat, traits: UITraitCollection) -> MathText.Projection? {
        guard width > 0, let parsed = try? MathText(text), !parsed.formulas.isEmpty else { return nil }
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
            glyph.addAttributes([.font: font, .paragraphStyle: style], range: NSRange(location: 0, length: glyph.length))
            value.replaceCharacters(in: formula.range, with: glyph)
            pixels -= area
            rendered.insert(index)
        }
        return rendered.isEmpty ? nil : parsed.projection(attachments: rendered)
    }
}
