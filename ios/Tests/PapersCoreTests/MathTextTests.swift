import Foundation
import Testing
@testable import PapersCore

@Test func reflowedProseAndAttachmentsKeepDistinctSelectionSemantics() throws {
    let source = #"👨🏽‍🔬 $\textit{A $\underline{G}$raph study}$: $x_i$ \textbf{95\% valid}."#
    let text = try MathText(source)
    #expect(text.formulas.map(\.literal) == ["$x_i$"])
    try #require(text.prose.count == 2)
    #expect(text.prose[0].pieces[1].styles == [.textit, .underline])
    let layout = text.projection(attachments: [0], prose: [0, 1])
    let visible = "👨🏽‍🔬 A Graph study: \u{fffc} 95% valid." as NSString
    #expect(layout.length == visible.length)
    #expect(layout.quote(NSRange(location: 0, length: visible.length)) == source)
    #expect(layout.quote(visible.range(of: "A Graph study")) == #"$\textit{A $\underline{G}$raph study}$"#)
    #expect(layout.quote(visible.range(of: "Graph")) == "Graph")
    #expect(layout.quote(visible.range(of: "Graph study: \u{fffc} 95%")) == "Graph study: $x_i$ 95%")
    #expect(layout.quote(visible.range(of: "\u{fffc} 95% valid")) == #"$x_i$ \textbf{95\% valid}"#)
    #expect(layout.formulaSource(at: visible.range(of: "G")) == nil)
    #expect(layout.formulaSource(at: visible.range(of: "\u{fffc}")) == "$x_i$")
    #expect(layout.visibleRange((source as NSString).range(of: "study")) == visible.range(of: "study"))
    #expect(layout.quote(NSRange(location: 1, length: 2)) == nil)
    for start in 0...layout.length {
        for end in start...layout.length {
            let span = NSRange(location: start, length: end - start)
            let raw = try #require(layout.originalRange(span))
            #expect(layout.visibleRange(raw) == span)
        }
    }
}

@Test func adjacentStylesDoNotBorrowDelimitersFromTheirNeighbours() throws {
    let source = #"\textbf{North}\emph{East}$a$\textit{West}📐"#
    let text = try MathText(source)
    try #require(text.prose.count == 3 && text.formulas.count == 1)
    let layout = text.projection(attachments: [0], prose: [0, 1, 2])
    let visible = "NorthEast\u{fffc}West📐" as NSString
    #expect(layout.quote(visible.range(of: "thEa")) == "thEa")
    #expect(layout.quote(visible.range(of: "East")) == #"\emph{East}"#)
    #expect(layout.quote(visible.range(of: "thEast\u{fffc}We")) == #"th\emph{East}$a$We"#)
    #expect(layout.quote(visible.range(of: "\u{fffc}West📐")) == #"$a$\textit{West}📐"#)
    #expect(layout.formulaSource(at: visible.range(of: "\u{fffc}")) == "$a$")
}

@Test func hiddenMarkupAndActiveLiteralSelectionsTakePriorityOverTypography() throws {
    let source = #"\textbf{One} \emph{two \underline{letters}} and $x_0$"#
    let text = try MathText(source)
    let raw = source as NSString
    let markup = raw.range(of: "underline")
    let content = raw.range(of: "letters")
    let crossing = raw.range(of: #"wo \underline{let"#)
    let all = NSRange(location: 0, length: raw.length)
    #expect(text.proseCandidates(preserving: [all], matches: [content]) == [0, 1])
    #expect(text.proseCandidates(preserving: [markup], matches: []) == [0])
    #expect(text.proseCandidates(preserving: [], matches: [crossing]) == [0])
    #expect(text.proseCandidates(preserving: [], matches: [markup]) == [0])
    #expect(text.proseCandidates(preserving: [crossing], matches: []) == [0])
    let original = text.projection(attachments: [0], prose: [0, 1])
    let chosen = try #require(original.visibleRange(crossing))
    #expect(original.quote(chosen) == "wo let")
    let preserved = try #require(original.originalRange(chosen))
    let drawn = text.proseCandidates(preserving: [preserved], matches: [], previous: original)
    let resized = text.projection(attachments: [], prose: drawn)
    #expect(drawn == [0, 1])
    #expect(resized.quote(try #require(resized.visibleRange(preserved))) == "wo let")
}

@Test func selectedEquationRestoresItsExactSourceOnce() throws {
    let source = #"👩🏽‍🔬 é α $x_i$ and $\\beta + 1$, bad $\unknown{z}$."#
    let text = try MathText(source)
    #expect(text.formulas.map(\.latex) == ["x_i", #"\beta + 1"#, #"\unknown{z}"#])
    let layout = text.projection(attachments: [0, 1])
    let visible = "👩🏽‍🔬 é α \u{fffc} and \u{fffc}, bad $\\unknown{z}$." as NSString
    #expect(layout.length == visible.length)
    #expect(layout.quote(NSRange(location: 0, length: layout.length)) == source)
    #expect(layout.quote(visible.range(of: "\u{fffc} and \u{fffc}")) == #"$x_i$ and $\\beta + 1$"#)
    #expect(layout.quote(visible.range(of: "and")) == "and")
    #expect(layout.quote(visible.range(of: "unknown")) == "unknown")
    let inside = (source as NSString).range(of: "beta")
    let hit = try #require(layout.visibleRange(inside))
    #expect(hit.length == 1)
    #expect(layout.quote(hit) == #"$\\beta + 1$"#)
    #expect(layout.originalRange(hit) == text.formulas[1].range)
    for start in 0...layout.length {
        for end in start...layout.length {
            let span = NSRange(location: start, length: end - start)
            let raw = try #require(layout.originalRange(span))
            #expect(layout.visibleRange(raw) == span)
        }
    }
}

@Test func formulaInspectionDistinguishesRepeatedSourceAndUnrenderableSelections() throws {
    let source = #"👋🏾 $x$ and $\\alpha + y$ then $\unknown{z}$ and $x$"#
    let raw = source as NSString
    let math = try MathText(source)
    try #require(math.formulas.count == 4)
    #expect(math.formulas[1].latex == #"\alpha + y"#)
    #expect(math.formulas[1].literal == #"$\\alpha + y$"#)
    #expect(math.formulaIndex(intersecting: raw.range(of: "alpha")) == 1)
    #expect(math.formulaIndex(intersecting: raw.range(of: "unknown")) == 2)
    #expect(math.formulaIndex(intersecting: raw.range(of: "$x$", options: .backwards)) == 3)
    let phrase = raw.range(of: #"y$ then $\unknown"#)
    #expect(math.formulaIndex(intersecting: phrase) == nil)
    for range in [raw.range(of: " then "), NSRange(location: 0, length: 0),
                  NSRange(location: -1, length: 7), NSRange(location: NSNotFound, length: 1),
                  NSRange(location: 1, length: .max)] {
        #expect(math.formulaIndex(intersecting: range) == nil)
    }
    let projection = math.projection(attachments: [0, 1, 3])
    for (index, formula) in math.formulas.enumerated() {
        let visible = try #require(projection.visibleRange(formula.range))
        let recovered = try #require(projection.originalRange(visible))
        #expect(math.formulaIndex(intersecting: recovered) == index)
        #expect(projection.quote(visible)?.utf8.elementsEqual(formula.literal.utf8) == true)
    }
}

@Test func formulaActionsUseLiteralDelimitersAndOnlyTheChosenAttachment() throws {
    let raw = #"a\#u{fffc} $11.25%$\(x_i\) then $\unknown$."#
    let math = try MathText(raw)
    try #require(math.formulas.count == 3)
    let layout = math.projection(attachments: [0, 1])
    let first = try #require(layout.visibleRange(math.formulas[0].range))
    let second = try #require(layout.visibleRange(math.formulas[1].range))
    #expect(layout.formulaSource(at: first) == "$11.25%$")
    #expect(layout.formulaSource(at: second) == #"\(x_i\)"#)
    #expect(layout.formulaSource(at: NSRange(location: 1, length: 1)) == nil)
    #expect(layout.formulaSource(at: NSRange(location: first.location, length: 2)) == nil)
    #expect(layout.formulaSource(at: NSRange(location: second.upperBound, length: 1)) == nil)
    #expect(layout.formulaSource(at: NSRange(location: NSNotFound, length: 1)) == nil)
    #expect(layout.quote(NSRange(location: first.location, length: 2)) == #"$11.25%$\(x_i\)"#)
}

@Test func reflowPreservesTheExactSelectionAcrossInlineAndLiteralFormulas() throws {
    let raw = #"👩🏽‍🔬 é $x_1$ + \(\beta\) then $x_1$ 完成"#
    let math = try MathText(raw)
    try #require(math.formulas.count == 3)
    let body = raw as NSString
    let first = body.range(of: "x_1")
    let last = body.range(of: "x_1", options: .backwards)
    let middle = math.formulas[1].range
    let between = NSRange(location: first.location, length: last.upperBound - first.location)
    for ranges in [[first, last], [between], [first, middle], [middle], [math.formulas[0].range]] {
        let eligible = math.attachmentCandidates(limit: 48, preserving: ranges)
        let folded = math.projection(attachments: eligible)
        for range in ranges {
            let selection = try #require(folded.visibleRange(range))
            #expect(folded.originalRange(selection) == range)
            #expect(folded.quote(selection)?.utf8.elementsEqual(body.substring(with: range).utf8) == true)
        }
    }
    #expect(math.attachmentCandidates(limit: 48, preserving: [between]) == IndexSet(integer: 1))
    #expect(math.attachmentCandidates(limit: 2, preserving: [first]) == IndexSet(integer: 1))
    #expect(math.attachmentCandidates(limit: 48, preserving: [middle]).count == 3)
    #expect(math.attachmentCandidates(limit: 0, preserving: []).isEmpty)
    for bad in [NSRange(location: NSNotFound, length: 2), NSRange(location: 2, length: Int.max)] {
        #expect(math.attachmentCandidates(limit: 48, preserving: [bad]).isEmpty)
    }
}

@Test func rotorNavigatesLiteralUTF16RangesWithoutWrappingOrLosingUnsupportedFormulas() throws {
    let raw = #"👩🏽‍🔬 é $x_1$\(β\) then $\unknown{2}$."#
    let math = try MathText(raw)
    let first = (raw as NSString).range(of: "$x_1$")
    let second = (raw as NSString).range(of: #"\(β\)"#)
    let last = (raw as NSString).range(of: #"$\unknown{2}$"#)
    #expect(math.formulaRange(relativeTo: nil, forward: true) == first)
    #expect(math.formulaRange(relativeTo: first, forward: true) == second)
    #expect(math.formulaRange(relativeTo: second, forward: true) == last)
    #expect(math.formulaRange(relativeTo: last, forward: true) == nil)
    #expect(math.formulaRange(relativeTo: nil, forward: false) == last)
    #expect(math.formulaRange(relativeTo: last, forward: false) == second)
    #expect(math.formulaRange(relativeTo: second, forward: false) == first)
    #expect(math.formulaRange(relativeTo: first, forward: false) == nil)
    let caret = NSRange(location: first.upperBound, length: 0)
    #expect(math.formulaRange(relativeTo: caret, forward: false) == first)
    #expect(math.formulaRange(relativeTo: caret, forward: true) == second)
    let gap = (raw as NSString).range(of: "then")
    #expect(math.formulaRange(relativeTo: gap, forward: false) == second)
    #expect(math.formulaRange(relativeTo: gap, forward: true) == last)
    for bad in [NSRange(location: NSNotFound, length: 1), NSRange(location: 2, length: Int.max)] {
        #expect(math.formulaRange(relativeTo: bad, forward: false) == nil)
        #expect(math.formulaRange(relativeTo: bad, forward: true) == nil)
    }
}

@Test func displayAndInlineMathKeepProseAndPricesLiteral() throws {
    let source = #"$15 billion paid in $35 increments. \$1.20 \(x\) \[x^2\] $$a$$"#
    let text = try MathText(source)
    #expect(text.formulas.map(\.display) == [false, true, true])
    #expect(text.formulas.map(\.latex) == ["x", "x^2", "a"])
    let layout = text.projection(attachments: [])
    #expect(layout.length == source.utf16.count)
    for f in text.formulas {
        #expect(layout.quote(f.range) == (source as NSString).substring(with: f.range))
    }
}

@Test func invalidSelectionAndIncompleteFormulaNeverCorruptAnExcerpt() throws {
    let text = try MathText("🧮 $x$ $unfinished{z$")
    #expect(text.formulas.count == 1)
    let layout = text.projection(attachments: [0])
    for bad in [NSRange(location: NSNotFound, length: 1), NSRange(location: -1, length: 1),
                NSRange(location: 1, length: Int.max), NSRange(location: 0, length: -5)] {
        #expect(layout.originalRange(bad) == nil)
        #expect(layout.visibleRange(bad) == nil)
        #expect(layout.quote(bad) == nil)
    }
    #expect(layout.quote(NSRange(location: 0, length: 1)) == nil)
    #expect(layout.quote(NSRange(location: layout.length, length: 1)) == nil)
    #expect(layout.quote(NSRange(location: 3, length: 1)) == "$x$")
}

@Test func typographicEscapesDoNotChangeTheSourceOrTheFollowingHit() throws {
    let text = try MathText(#"增长 $11.25%$ 👍🏽 per epoch"#)
    #expect(text.formulas.map(\.latex) == [#"11.25\%"#])
    let layout = text.projection(attachments: [0])
    #expect(layout.quote(NSRange(location: 3, length: 1)) == "$11.25%$")
    let visible = try #require(layout.visibleRange((text.source as NSString).range(of: "epoch")))
    #expect(layout.quote(visible) == "epoch")
}

@Test func textKitExcerptsNeverSplitOrRoundACharacter() throws {
    for character in ["🧮", "e\u{301}", "👩🏽‍🔬", "🇧🇪", "\r\n"] {
        let text = "A" + character + "B"
        let width = character.utf16.count
        let whole = NSRange(location: 1, length: width)
        #expect(MathText.excerpt(whole, in: text) == character)
        for i in 1..<width {
            #expect(MathText.excerpt(NSRange(location: 1, length: i), in: text) == nil)
            #expect(MathText.excerpt(NSRange(location: 1 + i, length: width - i), in: text) == nil)
        }
    }
    for invalid in [NSRange(location: NSNotFound, length: 1), NSRange(location: 1, length: Int.max)] {
        #expect(MathText.excerpt(invalid, in: "abc") == nil)
    }
    // A variation selector belongs to the closing delimiter. Do not detach it.
    let joined = try MathText("$x$\u{FE0F} and $y$")
    #expect(joined.formulas.map(\.latex) == ["y"])
}
