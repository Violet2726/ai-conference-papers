import SwiftMath
#if os(iOS)
import UIKit
#else
import AppKit
#endif

/// The app and the macOS study inspect the same parse tree and use the same
/// metrics. Failure always leaves the source in the selectable paragraph.
@MainActor
struct FormulaLayout {
    let size: CGSize
    let descent: CGFloat
    let line: MTMathListDisplay

    init?(_ latex: String, display: Bool, pointSize: CGFloat, color: MTColor, available: CGFloat) {
        guard pointSize.isFinite, pointSize > 0, available > 0, Self.permitted(latex) else { return nil }
        let label = MTMathUILabel(frame: .zero)
        label.displayErrorInline = false
        label.fontSize = pointSize
        label.textColor = color
        label.textAlignment = .center
        label.labelMode = display ? .display : .text
        label.latex = latex
        guard label.error == nil, Self.complete(label.mathList) else { return nil }
        let fitted = label.intrinsicContentSize
        // Leave room for italic overhangs. Never shrink a wide expression
        // below the reader's chosen size or clip it to the screen.
        let margin = max(1, ceil(pointSize * 0.06))
        let width = ceil(fitted.width) + margin * 2
        let height = ceil(max(fitted.height, pointSize / 2)) + margin * 2
        guard fitted.width > 0, fitted.height > 0, width <= min(available, 2048),
              height <= min(pointSize * 6, 384) else { return nil }
        let bounds = CGSize(width: width, height: height)
        label.frame = CGRect(origin: .zero, size: bounds)
        #if os(iOS)
        label.layoutIfNeeded()
        #else
        label.layoutSubtreeIfNeeded()
        #endif
        guard let line = label.displayList, line.width > 0, line.width <= width,
              line.ascent.isFinite, line.descent.isFinite, line.ascent + line.descent <= height else { return nil }
        self.line = line
        size = bounds
        descent = line.descent + (height - max(line.ascent + line.descent, pointSize / 2)) / 2
    }

    // No layout dimensions, macros, embedded content, colors or external
    // actions. Only symbol names known to the renderer and math structures
    // whose arguments can be checked below are admitted.
    private static let commands: Set<Substring> = [
        "frac", "dfrac", "tfrac", "binom", "sqrt", "left", "right", "middle",
        "overline", "underline", "hat", "widehat", "tilde", "widetilde", "dot", "ddot",
        "bar", "vec", "breve", "acute", "check", "grave", "overrightarrow", "overleftarrow",
        "mathrm", "mathsf", "mathbb", "mathcal", "mathit", "mathtt", "mathfrak", "mathbf",
        "boldsymbol", "operatorname", "text", "textrm", "textbf", "textit", "texttt",
        "limits", "nolimits", "quad", "qquad", "displaystyle", "textstyle",
        "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr", "biggl", "biggr",
        "Biggl", "Biggr", "lVert", "rVert", "lvert", "rvert",
    ]

    private static func permitted(_ text: String) -> Bool {
        guard !text.isEmpty, text.utf8.count <= 768 else { return false }
        var rest = text[...]
        var depth = 0
        var escapes = 0
        while let c = rest.popFirst() {
            switch c {
            case "\\":
                escapes += 1
                guard escapes <= 80, let next = rest.first else { return false }
                let name = rest.prefix { $0.isASCII && $0.isLetter }
                if name.isEmpty {
                    guard "{}|%#,!;: _".contains(next) else { return false }
                    rest.removeFirst()
                } else {
                    guard commands.contains(name) || MTMathAtomFactory.atom(forLatexSymbol: String(name)) != nil else {
                        return false
                    }
                    // SwiftMath lays some text hyphens out as math minus signs.
                    if name.hasPrefix("text") && rest.contains("-") { return false }
                    rest.removeFirst(name.count)
                }
            case "{":
                depth += 1
                if depth > 24 { return false }
            case "}":
                depth -= 1
                if depth < 0 { return false }
            case "$", "%", "#", "&", "\n", "\r", "\t": return false
            default:
                if c.isASCII && !c.isWhitespace && !c.isLetter && !c.isNumber && !"+-=<>/.,:;!?^_()[]|*'~".contains(c) {
                    return false
                }
            }
        }
        return depth == 0
    }

    // Parsers can accept a fraction with an empty denominator or a dangling
    // script. A nonempty image alone cannot establish content completeness.
    private static func complete(_ list: MTMathList?, depth: Int = 0) -> Bool {
        guard let list, !list.atoms.isEmpty, depth <= 32 else { return false }
        func valid(_ child: MTMathList?) -> Bool { complete(child, depth: depth + 1) }
        for atom in list.atoms {
            if atom.subScript != nil && !valid(atom.subScript) { return false }
            if atom.superScript != nil && !valid(atom.superScript) { return false }
            switch atom {
            case let fraction as MTFraction:
                if !valid(fraction.numerator) || !valid(fraction.denominator) { return false }
            case let radical as MTRadical:
                if !valid(radical.radicand) || (radical.degree != nil && !valid(radical.degree)) { return false }
            case let inner as MTInner:
                if !valid(inner.innerList) { return false }
            case let accent as MTAccent:
                if !valid(accent.innerList) { return false }
            case let over as MTOverLine:
                if !valid(over.innerList) { return false }
            case let under as MTUnderLine:
                if !valid(under.innerList) { return false }
            default:
                if atom.type == .placeholder || atom.type == .table { return false }
            }
        }
        return true
    }
}
