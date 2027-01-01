import UIKit
import SwiftUI
import PapersCore

struct FormulaSelection: Identifiable {
    let document: MathText
    let index: Int
    var id: Int { document.formulas[index].range.location }
    var literal: String { document.formulas[index].literal }
}

extension FormulaLayout {
    /// Draw from the same baseline for inline attachments and the larger
    /// reader. Charge rounded backing pixels before allocating the image.
    func image(format: UIGraphicsImageRendererFormat, budget: inout CGFloat) -> UIImage? {
        let pixels = ceil(size.width * format.scale) * ceil(size.height * format.scale)
        guard pixels <= budget else { return nil }
        budget -= pixels
        return UIGraphicsImageRenderer(size: size, format: format).image { context in
            context.cgContext.translateBy(x: 0, y: size.height)
            context.cgContext.scaleBy(x: 1, y: -1)
            line.draw(context.cgContext)
        }
    }
}

/// A separate reading surface lets a wide formula scroll horizontally
/// without turning the whole abstract into a horizontal scroll view.
struct FormulaReader: View {
    let start: FormulaSelection
    let annotate: (@MainActor (String) -> Void)?
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.colorScheme) private var scheme
    @Environment(\.displayScale) private var scale
    @ScaledMetric(relativeTo: .body) private var pointSize: CGFloat = 29
    @State private var current: Int?
    @State private var copied = false

    private func image(for item: MathText.Formula) -> UIImage? {
        let traits = UITraitCollection(userInterfaceStyle: scheme == .dark ? .dark : .light)
        let color = UIColor.label.resolvedColor(with: traits)
        let format = UIGraphicsImageRendererFormat(for: traits)
        format.scale = scale
        var pixels: CGFloat = 3_000_000
        return FormulaLayout(item.latex, display: item.display, pointSize: pointSize,
                             color: color, available: 2048)?.image(format: format, budget: &pixels)
    }

    var body: some View {
        let index = current ?? start.index
        let items = start.document.formulas
        let formula = items[index]
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let image = image(for: formula) {
                        ScrollView(.horizontal) {
                            Image(uiImage: image).padding(.horizontal, 4)
                        }
                        .scrollBounceBehavior(.basedOnSize)
                        .defaultScrollAnchor(.center, for: .alignment)
                        .padding(.vertical, 24)
                        .accessibilityHidden(true)
                        Divider()
                    }
                    Text("公式原文").font(.headline).accessibilityAddTraits(.isHeader)
                    Text(verbatim: formula.literal)
                        .font(.body.monospaced())
                        .speechAlwaysIncludesPunctuation()
                        .textSelection(.enabled)
                        .accessibilityIdentifier("formulaSource")
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(20)
            }
            .id(index)
            .navigationTitle("公式 \(index + 1) / \(items.count)")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成") { dismiss() }.accessibilityIdentifier("closeFormula")
                }
                ToolbarItemGroup(placement: .bottomBar) {
                    if items.count > 1 {
                        Button("上一个公式", systemImage: "chevron.left") {
                            current = index - 1
                            copied = false
                        }
                        .disabled(index == 0)
                        .accessibilityIdentifier("previousFormula")
                        Button("下一个公式", systemImage: "chevron.right") {
                            current = index + 1
                            copied = false
                        }
                        .disabled(index == items.count - 1)
                        .accessibilityIdentifier("nextFormula")
                        Spacer()
                    }
                    Button(copied ? "已复制" : "复制公式原文", systemImage: copied ? "checkmark" : "doc.on.doc") {
                        UIPasteboard.general.string = formula.literal
                        copied = true
                    }
                    .sensoryFeedback(.success, trigger: copied) { _, new in new }
                    .accessibilityIdentifier("copyFormula")
                    if let annotate {
                        Button("摘录到笔记", systemImage: "text.quote") {
                            annotate(formula.literal)
                            dismiss()
                        }
                        .accessibilityIdentifier("excerptFormula")
                    }
                }
            }
        }
        .presentationDetents(typeSize.isAccessibilitySize ? [.large] : [.medium, .large])
    }
}
