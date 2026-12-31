import UIKit
import SwiftUI
import PapersCore

struct ArticleDisplayMenu: View {
    @AppStorage("article.serif") private var serif = true
    @AppStorage("article.scale") private var size = 0
    @AppStorage("article.spacious") private var spacious = false

    var body: some View {
        Menu("阅读外观", systemImage: "textformat.size") {
            Picker("摘要字号", selection: $size) {
                Text("系统字号").tag(0)
                Text("稍大").tag(1)
                Text("大号").tag(2)
            }
            Toggle("英文衬线字体", isOn: $serif)
            Toggle("宽松行距", isOn: $spacious)
        }
        .accessibilityIdentifier("articleDisplay")
    }
}

/// Keep system selection, Copy, Look Up and Translate. The added note action
/// receives the user's exact selection, including math, punctuation and line breaks.
struct ResearchText: UIViewRepresentable {
    let text: String
    var translated = false
    var matches: [SearchMatch] = []
    let annotate: @MainActor (String) -> Void
    @Environment(\.dynamicTypeSize) private var typeSize
    @AppStorage("article.serif") private var serif = true
    @AppStorage("article.scale") private var size = 0
    @AppStorage("article.spacious") private var spacious = false

    @MainActor final class Coordinator: NSObject, UITextViewDelegate {
        var annotate: @MainActor (String) -> Void
        var last: Layout?

        init(_ annotate: @escaping @MainActor (String) -> Void) { self.annotate = annotate }

        func textView(_ textView: UITextView, editMenuForTextInRanges ranges: [NSValue],
                      suggestedActions: [UIMenuElement]) -> UIMenu? {
            let source = textView.attributedText.string as NSString
            let quotes = ranges.compactMap { value -> String? in
                let range = value.rangeValue
                guard range.location != NSNotFound, range.location <= source.length, range.length > 0,
                      range.length <= source.length - range.location else { return nil }
                return source.substring(with: range)
            }
            let quote = quotes.joined(separator: "\n…\n")
            guard !quote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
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
        let serif, spacious: Bool
        let matches: [SearchMatch]
    }

    func makeCoordinator() -> Coordinator { Coordinator(annotate) }
    func makeUIView(context: Context) -> UITextView {
        let view = UITextView(usingTextLayoutManager: true)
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

    func sizeThatFits(_ proposal: ProposedViewSize, uiView: UITextView, context: Context) -> CGSize? {
        guard let width = proposal.width, width.isFinite, width > 0 else { return nil }
        let size = uiView.sizeThatFits(CGSize(width: width, height: .greatestFiniteMagnitude))
        return CGSize(width: width, height: ceil(size.height))
    }

    func updateUIView(_ view: UITextView, context: Context) {
        let layout = Layout(text: text, typeSize: typeSize, size: size, serif: serif && !translated,
                            spacious: spacious, matches: matches)
        context.coordinator.annotate = annotate
        view.accessibilityIdentifier = translated ? "translatedAbstract" : "abstract"
        guard context.coordinator.last != layout else { return }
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
        let scalars = text.unicodeScalars
        for match in matches where match.field == "abstract" {
            guard let lower = match.start, let upper = match.end, lower >= 0, upper > lower, upper <= scalars.count else { continue }
            let a = scalars.index(scalars.startIndex, offsetBy: lower)
            let b = scalars.index(a, offsetBy: upper - lower)
            let range = NSRange(a..<b, in: text)
            value.addAttributes([.backgroundColor: UIColor.systemYellow.withAlphaComponent(0.29),
                                 .underlineStyle: NSUnderlineStyle.single.rawValue,
                                 .underlineColor: UIColor.secondaryLabel], range: range)
        }
        view.attributedText = value
        context.coordinator.last = layout
    }
}
