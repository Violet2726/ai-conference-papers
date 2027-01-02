import CryptoKit
import UIKit
import XCTest

@MainActor
final class PapersUITests: XCTestCase {
    private func launch() -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-AppleLanguages", "(zh-Hans)", "-AppleLocale", "zh_CN"]
        app.launch()
        let field = app.searchFields.firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 20))
        return app
    }

    private func type(_ text: String, in field: XCUIElement, app: XCUIApplication) {
        field.tap()
        // UIKit may replace the field as search activates. Type into the focused app.
        let keyboard = app.keyboards.firstMatch
        if !keyboard.waitForExistence(timeout: 15) {
            field.tap()
            XCTAssertTrue(keyboard.waitForExistence(timeout: 15))
        }
        app.typeText(text)
    }

    private func capture(_ name: String) {
        let image = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        image.name = name
        image.lifetime = .keepAlways
        add(image)
    }

    private func selectTab(_ name: String, in app: XCUIApplication) {
        let tab = app.tabBars.buttons[name]
        XCTAssertTrue(tab.waitForExistence(timeout: 20), name)
        XCTAssertTrue(tab.wait(for: \.isHittable, toEqual: true, timeout: 10), name)
        tab.tap()
        XCTAssertTrue(tab.wait(for: \.isSelected, toEqual: true, timeout: 10), "未切换至\(name)")
    }

    private func paste(in field: XCUIElement, app: XCUIApplication) {
        field.tap()
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 10))
        let paste = app.descendants(matching: .any).matching(
            NSPredicate(format: "label == %@ OR label == %@", "粘贴", "Paste")
        ).firstMatch
        if !paste.exists { field.press(forDuration: 0.7) }
        XCTAssertTrue(paste.waitForExistence(timeout: 10))
        paste.tap()
    }

    func testCatalogDownload() throws {
        let app = launch()
        capture("First launch")
        let settings = app.buttons["account"]
        XCTAssertTrue(settings.waitForExistence(timeout: 15))
        settings.tap()
        let storage = app.descendants(matching: .any).matching(identifier: "catalogData").firstMatch
        if !storage.exists || !storage.isHittable { app.swipeUp() }
        XCTAssertTrue(storage.waitForExistence(timeout: 15))
        storage.tap()
        let picker = app.descendants(matching: .any).matching(identifier: "chooseCatalog").firstMatch
        XCTAssertTrue(picker.waitForExistence(timeout: 30))
        capture("Catalog storage")
        picker.tap()
        let select = app.buttons["selectCatalog"]
        XCTAssertTrue(select.waitForExistence(timeout: 90))
        select.tap()
        let apply = app.buttons["applyCatalog"]
        XCTAssertTrue(apply.wait(for: \.isEnabled, toEqual: true, timeout: 30))
        capture("Offline scope")
        apply.tap()
        // The picker is leaving and progress rows can change with every
        // batch. Ask only for the final status text, without enumerating
        // every descendant of both lists during this transition.
        capture("Offline request")
        let status = app.staticTexts.matching(identifier: "catalogStatus").firstMatch
        XCTAssertTrue(status.waitForExistence(timeout: 300))
        XCTAssertEqual(status.label, "离线范围已更新。")
        capture("Offline catalog")
    }

    func testCatalogTabs() throws {
        let app = launch()
        for name in ["检索", "书库", "翻译"] {
            XCTAssertTrue(app.tabBars.buttons[name].isHittable, name)
        }
        let year = app.buttons["2025"]
        XCTAssertTrue(year.waitForExistence(timeout: 10))
        year.tap()
        let edition = app.buttons["edition-acl/2025"]
        XCTAssertTrue(edition.waitForExistence(timeout: 10))
        selectTab("翻译", in: app)
        XCTAssertTrue(app.navigationBars["翻译"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["离线 PDF"].waitForExistence(timeout: 10))
        capture("Translation tab")
        selectTab("检索", in: app)
        XCTAssertTrue(edition.waitForExistence(timeout: 10))
        XCTAssertTrue(year.isSelected)
        XCTAssertTrue(app.searchFields.firstMatch.isHittable)
        capture("Restored catalog year")
    }

    func testNativeMathAndLiteralSource() throws {
        let app = launch()
        func openPaper() {
            let field = app.searchFields.firstMatch
            XCTAssertTrue(field.waitForExistence(timeout: 20))
            type("icml-2023-23694", in: field, app: app)
            let row = app.descendants(matching: .any).matching(identifier: "hit-icml-2023-23694").firstMatch
            XCTAssertTrue(row.waitForExistence(timeout: 25))
            row.tap()
        }
        openPaper()
        let typeset = app.descendants(matching: .any).matching(identifier: "typesetAbstract").firstMatch
        let source = app.descendants(matching: .any).matching(identifier: "abstract").firstMatch
        let display = app.buttons["articleDisplay"]
        func toggle() {
            XCTAssertTrue(display.waitForExistence(timeout: 10))
            display.tap()
            let item = app.descendants(matching: .any).matching(
                NSPredicate(format: "identifier == %@ OR label == %@", "typesetMath", "公式与行内样式")
            ).firstMatch
            XCTAssertTrue(item.waitForExistence(timeout: 10))
            item.tap()
        }
        XCTAssertTrue(typeset.waitForExistence(timeout: 15))
        let normalHeight = typeset.frame.height
        XCTAssertGreaterThan(normalHeight, 0)
        capture("Inline notation")
        // On a default-size iPhone 17 the first attachment starts the
        // second line. Tap the ink, not the view's (off-screen) centre.
        let font = UIFont.preferredFont(forTextStyle: .body)
        func openFormula(in view: XCUIElement, line: CGFloat = 1.75) {
            let point = view.coordinate(withNormalizedOffset: .zero).withOffset(
                CGVector(dx: font.pointSize * 3, dy: font.lineHeight * line)
            )
            XCTAssertTrue(app.frame.contains(point.screenPoint))
            point.tap()
            XCTAssertTrue(app.buttons["closeFormula"].waitForExistence(timeout: 10))
        }
        let first = #"$\{(x_1, y_1), \ldots, (x_n, y_n)\}$"#
        func literal(_ expected: String) -> XCUIElement {
            app.descendants(matching: .any).matching(
                NSPredicate(format: "identifier == 'formulaSource' AND label == %@", expected)
            ).firstMatch
        }
        openFormula(in: typeset)
        XCTAssertTrue(literal(first).waitForExistence(timeout: 10))
        let previous = app.buttons["previousFormula"]
        XCTAssertFalse(previous.isEnabled)
        capture("Formula detail")
        app.buttons["nextFormula"].tap()
        XCTAssertTrue(literal(#"$y_{n+1}$"#).waitForExistence(timeout: 10))
        previous.tap()
        XCTAssertTrue(literal(first).waitForExistence(timeout: 10))
        let copy = app.buttons["copyFormula"]
        XCTAssertTrue(copy.wait(for: \.isHittable, toEqual: true, timeout: 10))
        copy.tap()
        XCTAssertTrue(copy.wait(for: \.label, toEqual: "已复制", timeout: 10))
        capture("Formula actions")
        app.buttons["closeFormula"].tap()
        XCTAssertTrue(literal(first).waitForNonExistence(timeout: 10))

        // Paste inside the app through UIKit's edit menu. A copy action
        // disappearing doesn't prove what landed on the pasteboard.
        app.buttons["notes"].tap()
        let note = app.textViews["note"]
        XCTAssertTrue(note.waitForExistence(timeout: 10))
        paste(in: note, app: app)
        let pasted = app.textViews.matching(NSPredicate(format: "identifier == 'note' AND value == %@", first)).firstMatch
        XCTAssertTrue(pasted.waitForExistence(timeout: 10))
        // Record the bytes UIKit actually pasted while this action owns
        // the clipboard. Other tests can legitimately copy a different item.
        let observed = try XCTUnwrap(pasted.value as? String)
        XCTAssertTrue(observed.utf8.elementsEqual(first.utf8))
        let digest = SHA256.hash(data: Data(observed.utf8)).map { String(format: "%02x", $0) }.joined()
        capture("Pasted formula_\(digest)")
        let done = app.buttons["finishNote"]
        XCTAssertTrue(done.wait(for: \.isEnabled, toEqual: true, timeout: 12))
        done.tap()
        XCTAssertTrue(note.waitForNonExistence(timeout: 10))
        openFormula(in: typeset)
        XCTAssertTrue(literal(first).waitForExistence(timeout: 10))
        let quote = app.buttons["excerptFormula"]
        XCTAssertTrue(quote.wait(for: \.isHittable, toEqual: true, timeout: 10))
        quote.tap()
        XCTAssertTrue(literal(first).waitForNonExistence(timeout: 10))
        app.buttons["notes"].tap()
        let expected = first + "\n\n〔原文摘要〕\n" + first
        let reading = app.descendants(matching: .any).matching(identifier: "typesetNote").firstMatch
        XCTAssertTrue(reading.waitForExistence(timeout: 12))
        XCTAssertFalse(note.exists)
        capture("Typeset note")
        // The first line is the pasted expression. The second occurrence
        // is the independent, attributed excerpt in the same saved note.
        openFormula(in: reading, line: 0.6)
        XCTAssertTrue(literal(first).waitForExistence(timeout: 10))
        XCTAssertFalse(app.buttons["excerptFormula"].exists)
        let next = app.buttons["nextFormula"]
        XCTAssertTrue(next.isEnabled)
        next.tap()
        XCTAssertTrue(next.wait(for: \.isEnabled, toEqual: false, timeout: 10))
        XCTAssertTrue(previous.isEnabled)
        XCTAssertTrue(literal(first).exists)
        app.buttons["closeFormula"].tap()
        XCTAssertTrue(literal(first).waitForNonExistence(timeout: 10))
        app.buttons["编辑笔记"].tap()
        let excerpt = app.textViews.matching(NSPredicate(format: "identifier == 'note' AND value == %@", expected)).firstMatch
        XCTAssertTrue(excerpt.waitForExistence(timeout: 12))
        let hide = app.buttons["dismissKeyboard"]
        XCTAssertTrue(hide.wait(for: \.isHittable, toEqual: true, timeout: 8))
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 8))
        capture("Formula excerpt")
        hide.tap()
        XCTAssertTrue(app.keyboards.firstMatch.waitForNonExistence(timeout: 8))
        XCTAssertTrue(excerpt.exists)
        app.buttons["finishNote"].tap()
        XCTAssertTrue(excerpt.waitForNonExistence(timeout: 10))
        toggle()
        XCTAssertTrue(source.waitForExistence(timeout: 10))
        XCTAssertTrue((source.value as? String ?? source.label).contains(#"$y_{n+1}$"#))
        capture("Literal abstract")
        toggle()
        XCTAssertTrue(typeset.waitForExistence(timeout: 10))
        XCTAssertFalse(source.exists)
        capture("Restored notation")
        app.terminate()
        app.launchArguments += ["-UIPreferredContentSizeCategoryName", UIContentSizeCategory.accessibilityLarge.rawValue]
        app.launch()
        openPaper()
        XCTAssertTrue(app.buttons["articleDisplay"].waitForExistence(timeout: 15))
        if !typeset.exists || typeset.frame.minY > app.frame.midY { app.swipeUp(velocity: .slow) }
        XCTAssertTrue(typeset.waitForExistence(timeout: 15))
        XCTAssertGreaterThan(typeset.frame.height, normalHeight * 1.3)
        XCTAssertTrue(typeset.frame.intersects(app.frame))
        capture("Large type notation")
    }

    func testStyledAbstract() throws {
        let app = launch()
        type("neurips-2025-jR1lvwexLt", in: app.searchFields.firstMatch, app: app)
        let row = app.descendants(matching: .any).matching(identifier: "hit-neurips-2025-jR1lvwexLt").firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 25))
        row.tap()
        let paragraph = app.descendants(matching: .any).matching(identifier: "typesetAbstract").firstMatch
        XCTAssertTrue(paragraph.waitForExistence(timeout: 15))
        let text = paragraph.value as? String ?? paragraph.label
        XCTAssertTrue(text.contains("plasticity"))
        XCTAssertTrue(text.contains("Self-Evolving Pseudo-Rehearsal for Catastrophic Forgetting with Task Similarity(SERS)"))
        XCTAssertFalse(text.contains(#"\text"#))
        XCTAssertFalse(text.contains("\u{fffc}"))
        // The name is in the middle of the paragraph. Leave the wrapped
        // letters on screen so the captured typography can be reviewed.
        if paragraph.frame.midY > app.frame.maxY * 0.75 {
            app.swipeUp(velocity: .slow)
        }
        XCTAssertTrue(paragraph.frame.intersects(app.frame))
        capture("Wrapped method name")
    }

    func testPrintedNameAndLiteralSearch() throws {
        let app = launch()
        type("K2VAE", in: app.searchFields.firstMatch, app: app)
        let hit = app.descendants(matching: .any).matching(identifier: "hit-icml-2025-71Mm8GDGYd").firstMatch
        XCTAssertTrue(hit.waitForExistence(timeout: 25))
        let literal = app.buttons["literalSearch"]
        XCTAssertTrue(literal.waitForExistence(timeout: 12))
        capture("Printed model name")
        literal.tap()
        let empty = app.descendants(matching: .any).matching(identifier: "noResults").firstMatch
        XCTAssertTrue(empty.waitForExistence(timeout: 20))
        XCTAssertFalse(hit.exists)
        XCTAssertFalse(literal.exists)
    }

    func testFindAuthorInLongByline() throws {
        let app = launch()
        let elements = app.descendants(matching: .any)
        type("neurips-2026-TGSeFxFoPi", in: app.searchFields.firstMatch, app: app)
        let paper = elements.matching(identifier: "hit-neurips-2026-TGSeFxFoPi").firstMatch
        XCTAssertTrue(paper.waitForExistence(timeout: 25))
        paper.tap()
        let authors = elements.matching(identifier: "authors").firstMatch
        XCTAssertTrue(authors.waitForExistence(timeout: 12))
        authors.tap()
        let first = elements.matching(identifier: "author-0").firstMatch
        XCTAssertTrue(first.waitForExistence(timeout: 12))
        let field = app.searchFields.firstMatch
        XCTAssertTrue(field.wait(for: \.isHittable, toEqual: true, timeout: 10))
        let repeated = "David David"
        type(repeated, in: field, app: app)
        let empty = elements.matching(identifier: "noAuthors").firstMatch
        XCTAssertTrue(empty.waitForExistence(timeout: 10))
        XCTAssertFalse(first.exists)
        // Keep the original position while typing the surname first.
        app.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: repeated.count) + "adelani Dav")
        let last = elements.matching(identifier: "author-336").firstMatch
        XCTAssertTrue(last.waitForExistence(timeout: 10))
        XCTAssertTrue(last.wait(for: \.isHittable, toEqual: true, timeout: 10))
        XCTAssertTrue(last.label.contains("David Adelani"))
        XCTAssertFalse(empty.exists)
        XCTAssertFalse(first.exists)
        capture("Filtered byline")
    }

    func testTopicSearchAndReturn() throws {
        let app = launch()
        let query = "long document summarization factual consistency"
        type(query + "\n", in: app.searchFields.firstMatch, app: app)
        let elements = app.descendants(matching: .any)
        let exact = elements.matching(identifier: "hit-acl-2026-long.1472").firstMatch
        let other = elements.matching(identifier: "hit-acl-2023-long.844").firstMatch
        let explore = elements.matching(identifier: "exploreTopic").firstMatch
        XCTAssertTrue(exact.waitForExistence(timeout: 25))
        XCTAssertTrue(explore.wait(for: \.isHittable, toEqual: true, timeout: 12))
        XCTAssertFalse(other.exists)
        capture("Strict question")
        explore.tap()
        let bar = app.navigationBars["主题探索"]
        XCTAssertTrue(bar.waitForExistence(timeout: 12))
        XCTAssertTrue(other.waitForExistence(timeout: 25))
        XCTAssertFalse(explore.exists)
        let interpretation = elements.matching(identifier: "queryInterpretation").firstMatch
        XCTAssertTrue(interpretation.wait(for: \.isHittable, toEqual: true, timeout: 12))
        XCTAssertTrue(interpretation.label.contains(query))
        XCTAssertFalse(app.buttons["clearFilters"].exists)
        capture("Partial matches")
        interpretation.tap()
        let terms = "long · document · summarization · factual · consistency"
        let expanded = app.staticTexts.matching(NSPredicate(format: "label == %@", terms)).firstMatch
        XCTAssertTrue(expanded.waitForExistence(timeout: 10))
        capture("Topic terms")
        bar.buttons.firstMatch.tap()
        XCTAssertTrue(explore.waitForExistence(timeout: 12))
        XCTAssertTrue(exact.exists)
        XCTAssertFalse(other.exists)
        XCTAssertEqual(app.searchFields.firstMatch.value as? String, query)
        capture("Restored question")
    }

    func testSearchAndEvidence() throws {
        let app = launch()
        let field = app.searchFields.firstMatch
        capture("Catalog")
        // Correct the last digit while search stays focused.
        type("acl-2023-short.132", in: field, app: app)
        app.typeText(XCUIKeyboardKey.delete.rawValue + "3")
        let row = app.descendants(matching: .any).matching(identifier: "hit-acl-2023-short.133").firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 25))
        XCTAssertFalse(app.descendants(matching: .any)["hit-acl-2023-short.132"].exists)
        capture("Exact match")
        let menu = app.buttons["searchOptions"]
        XCTAssertTrue(menu.waitForExistence(timeout: 10))
        menu.tap()
        let share = app.buttons["shareSearch"]
        XCTAssertTrue(share.waitForExistence(timeout: 10))
        share.tap()
        let file = app.descendants(matching: .any).matching(identifier: "exportReview").firstMatch
        XCTAssertTrue(file.waitForExistence(timeout: 15))
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "shareSearchURL").firstMatch.exists)
        capture("Review export")
        app.buttons["finishShareSearch"].tap()
        XCTAssertTrue(file.waitForNonExistence(timeout: 10))
        row.tap()
        let evidence = app.buttons["evidence"]
        XCTAssertTrue(evidence.waitForExistence(timeout: 10))
        capture("Paper")
        evidence.tap()
        XCTAssertTrue(app.staticTexts["acl-2023-short.133"].waitForExistence(timeout: 10))
        capture("Provenance")
        app.buttons["closeEvidence"].tap()
        let authors = app.descendants(matching: .any).matching(identifier: "authors").firstMatch
        XCTAssertTrue(authors.waitForExistence(timeout: 12))
        authors.tap()
        let person = app.descendants(matching: .any).matching(identifier: "author-0").firstMatch
        XCTAssertTrue(person.waitForExistence(timeout: 12))
        capture("Byline")
        person.tap()
        // A different ACL paper with the same matching name at index 3.
        let related = app.descendants(matching: .any).matching(identifier: "hit-acl-2026-long.1895").firstMatch
        XCTAssertTrue(related.waitForExistence(timeout: 25))
        capture("Author search")
        related.tap()
        XCTAssertTrue(evidence.waitForExistence(timeout: 12))
        evidence.tap()
        XCTAssertTrue(app.staticTexts["acl-2026-long.1895"].waitForExistence(timeout: 12))
        let credits = app.descendants(matching: .any).matching(identifier: "authorEvidence-3")
        XCTAssertTrue(credits.firstMatch.waitForExistence(timeout: 10))
        XCTAssertEqual(credits.count, 1)
        XCTAssertTrue(credits.firstMatch.label.contains("Weizhe Lin"))
        capture("Author evidence")
    }

    func testSharedSearchLink() throws {
        let app = launch()
        let id = "acl-2023-short.133"
        let field = app.searchFields.firstMatch
        func item(_ name: String) -> XCUIElement {
            app.descendants(matching: .any).matching(identifier: name).firstMatch
        }
        type(id, in: field, app: app)
        let original = item("hit-" + id)
        XCTAssertTrue(original.waitForExistence(timeout: 25))
        let menu = app.buttons["searchOptions"]
        XCTAssertTrue(menu.waitForExistence(timeout: 10))
        menu.tap()
        let share = app.buttons["shareSearch"]
        XCTAssertTrue(share.waitForExistence(timeout: 10))
        share.tap()
        let link = item("shareSearchURL")
        XCTAssertTrue(link.waitForExistence(timeout: 15))
        link.tap()
        let copy = app.descendants(matching: .any).matching(NSPredicate(
            format: "identifier == %@ OR label IN %@", "com.apple.UIKit.activity.CopyToPasteboard",
            ["拷贝", "复制", "Copy"] as NSArray
        )).firstMatch
        XCTAssertTrue(copy.waitForExistence(timeout: 12))
        copy.tap()
        XCTAssertTrue(copy.waitForNonExistence(timeout: 12))

        // Start a fresh search. The URL must survive the activity sheet and
        // an actual paste, with no access to the runner's clipboard.
        app.terminate()
        app.launch()
        XCTAssertTrue(field.waitForExistence(timeout: 20))
        XCTAssertFalse(original.exists)
        paste(in: field, app: app)
        let checked = item("reviewed-" + id)
        XCTAssertTrue(checked.waitForExistence(timeout: 20))
        capture("Verified link")
        item("useReviewedQuery").tap()
        XCTAssertTrue(checked.waitForNonExistence(timeout: 10))
        XCTAssertTrue(original.waitForExistence(timeout: 20))
        capture("Reopened search")
    }

    func testSaveAndRelaunchOffline() throws {
        let app = launch()
        let field = app.searchFields.firstMatch
        type("aaai-2023-25070", in: field, app: app)
        let row = app.descendants(matching: .any).matching(identifier: "hit-aaai-2023-25070").firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 25))
        row.tap()
        let bookmark = app.buttons["bookmark"]
        XCTAssertTrue(bookmark.waitForExistence(timeout: 10))
        bookmark.tap()
        XCTAssertTrue(app.buttons["unbookmark"].waitForExistence(timeout: 10))
        let notes = app.buttons["notes"]
        XCTAssertTrue(notes.waitForExistence(timeout: 8))
        XCTAssertTrue(notes.isHittable)
        capture("Bookmark and actions")
        notes.tap()
        let note = app.textViews["note"]
        XCTAssertTrue(note.waitForExistence(timeout: 10))
        let tag = app.textFields["tagField"]
        XCTAssertTrue(tag.waitForExistence(timeout: 8))
        type("Agents", in: tag, app: app)
        let focusNote = app.buttons["focusNote"]
        let focusTag = app.buttons["focusTag"]
        XCTAssertTrue(focusNote.wait(for: \.isHittable, toEqual: true, timeout: 8))
        focusNote.tap()
        XCTAssertTrue(focusTag.wait(for: \.isHittable, toEqual: true, timeout: 8))
        app.typeText("Ad hoc teamwork")
        XCTAssertTrue(app.textViews.matching(NSPredicate(format: "identifier == 'note' AND value == 'Ad hoc teamwork'")).firstMatch.waitForExistence(timeout: 12))
        capture("Note")
        focusTag.tap()
        XCTAssertTrue(focusNote.wait(for: \.isHittable, toEqual: true, timeout: 8))
        XCTAssertEqual(tag.value as? String, "Agents")
        XCTAssertTrue(tag.isHittable)
        XCTAssertLessThanOrEqual(tag.frame.maxY, focusNote.frame.minY)
        capture("Tag input")
        app.buttons["addTag"].tap()
        XCTAssertTrue(app.buttons["tag-Agents"].waitForExistence(timeout: 8))
        let done = app.buttons["finishNote"]
        XCTAssertTrue(done.waitForExistence(timeout: 10))
        XCTAssertTrue(done.wait(for: \.isEnabled, toEqual: true, timeout: 12))
        done.tap()
        XCTAssertTrue(note.waitForNonExistence(timeout: 8))
        app.terminate()
        app.launch()
        selectTab("书库", in: app)
        let cell = app.descendants(matching: .any).matching(identifier: "saved-aaai-2023-25070").firstMatch
        XCTAssertTrue(cell.waitForExistence(timeout: 10))
        capture("Saved")
        app.buttons["libraryReferences"].tap()
        let export = app.buttons["exportReferences"]
        XCTAssertTrue(export.waitForExistence(timeout: 12))
        let preview = app.staticTexts["referencePreview"]
        XCTAssertTrue(preview.waitForExistence(timeout: 8))
        XCTAssertTrue(preview.label.contains("@inproceedings"))
        XCTAssertFalse(preview.label.contains("Agents"))
        capture("Bibliography")
        app.buttons["closeReferences"].tap()
        XCTAssertTrue(export.waitForNonExistence(timeout: 8))
        cell.tap()
        XCTAssertTrue(app.buttons["unbookmark"].waitForExistence(timeout: 8))
        app.buttons["notes"].tap()
        XCTAssertTrue(note.waitForExistence(timeout: 10))
        XCTAssertEqual(note.value as? String, "Ad hoc teamwork")
        XCTAssertTrue(app.buttons["tag-Agents"].waitForExistence(timeout: 10))
    }

    // The toolbar can name a saved destination while PDFKit is still
    // displaying page one. Independently inspect the page under the center.
    private func expectVisiblePage(_ page: Int, in app: XCUIApplication,
                                   file: StaticString = #filePath, line: UInt = #line) {
        let viewport = app.descendants(matching: .any).matching(identifier: "pdfViewport").firstMatch
        let actual = app.descendants(matching: .any).matching(NSPredicate(
            format: "identifier == 'pdfViewport' AND value == %@", "当前可见第 \(page) 页")).firstMatch
        XCTAssertTrue(actual.waitForExistence(timeout: 8),
                      "Expected rendered page \(page), PDFKit reports \(String(describing: viewport.value))",
                      file: file, line: line)
    }

    private func panAcrossPage(in app: XCUIApplication, toRight: Bool) {
        // Drag the paper horizontally, stopping on the page before lifting
        // the finger. This exercises PDFKit, not a navigation button.
        let a = app.coordinate(withNormalizedOffset: CGVector(dx: 0.09, dy: 0.46))
        let b = app.coordinate(withNormalizedOffset: CGVector(dx: 0.91, dy: 0.46))
        (toRight ? b : a).press(forDuration: 0.06, thenDragTo: toRight ? a : b,
                                withVelocity: .slow, thenHoldForDuration: 0.15)
    }

    private func openDownloads(in app: XCUIApplication) {
        selectTab("书库", in: app)
        let downloads = app.descendants(matching: .any).matching(identifier: "downloads").firstMatch
        XCTAssertTrue(downloads.waitForExistence(timeout: 10))
        downloads.tap()
    }

    func testPublishedPDFAndOfflineResume() throws {
        let app = launch()
        let field = app.searchFields.firstMatch
        type("acl-2023-short.133", in: field, app: app)
        let row = app.descendants(matching: .any).matching(identifier: "hit-acl-2023-short.133").firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 20))
        row.tap()
        let open = app.buttons["openPDF"]
        XCTAssertTrue(open.waitForExistence(timeout: 15))
        open.tap()
        let page = app.buttons["readerPage"]
        guard page.waitForExistence(timeout: 60) else {
            capture("Download failure")
            XCTFail("The ACL publisher PDF did not open")
            return
        }
        capture("PDF")
        app.buttons["readerNext"].tap()
        XCTAssertTrue(page.wait(for: \.label, toEqual: "跳至页码，当前第 2 页", timeout: 8))
        let focus = app.buttons["readerColumn"]
        focus.tap()
        let column = app.buttons.matching(NSPredicate(format: "identifier == 'readerColumn' AND value == '左栏'")).firstMatch
        let rightColumn = app.buttons.matching(NSPredicate(format: "identifier == 'readerColumn' AND value == '右栏'")).firstMatch
        XCTAssertTrue(column.waitForExistence(timeout: 15))
        capture("Left column")
        app.buttons["readerNext"].tap()
        XCTAssertTrue(rightColumn.waitForExistence(timeout: 8))
        capture("Right column")
        panAcrossPage(in: app, toRight: false)
        XCTAssertTrue(column.waitForExistence(timeout: 8))
        expectVisiblePage(2, in: app)
        capture("Panned left column")
        app.buttons["readerNext"].tap()
        XCTAssertTrue(rightColumn.waitForExistence(timeout: 8))
        expectVisiblePage(2, in: app)
        app.buttons["readerFind"].tap()
        let find = app.searchFields.firstMatch
        XCTAssertTrue(find.waitForExistence(timeout: 10))
        // The publisher wraps this word across lines on page one.
        type("typically", in: find, app: app)
        let hit = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'pdfHit-'")).firstMatch
        XCTAssertTrue(hit.waitForExistence(timeout: 15))
        XCTAssertTrue(hit.label.contains("typically"), hit.label)
        capture("Find")
        hit.tap()
        let quote = app.buttons["excerpt"]
        XCTAssertTrue(quote.waitForExistence(timeout: 10))
        capture("Wrapped selection")
        let nextHit = app.buttons["readerNextMatch"]
        XCTAssertTrue(nextHit.waitForExistence(timeout: 10))
        XCTAssertTrue(nextHit.wait(for: \.isEnabled, toEqual: true, timeout: 10))
        nextHit.tap()
        let priorHit = app.buttons["readerPreviousMatch"]
        XCTAssertTrue(priorHit.wait(for: \.isEnabled, toEqual: true, timeout: 12))
        capture("Next match")
        priorHit.tap()
        XCTAssertTrue(nextHit.wait(for: \.isEnabled, toEqual: true, timeout: 12))
        XCTAssertTrue(quote.waitForExistence(timeout: 10))
        let printed = try XCTUnwrap(quote.value as? String)
        XCTAssertEqual(printed.components(separatedBy: CharacterSet.letters.inverted).joined(), "typically")
        quote.tap()
        XCTAssertTrue(quote.waitForNonExistence(timeout: 8))
        let back = app.buttons["readerBack"]
        XCTAssertTrue(back.waitForExistence(timeout: 10))
        back.tap()
        XCTAssertTrue(page.wait(for: \.label, toEqual: "跳至页码，当前第 2 页", timeout: 12))
        XCTAssertTrue(rightColumn.waitForExistence(timeout: 12))
        focus.tap()
        page.tap()
        let third = app.buttons["page-3"]
        XCTAssertTrue(third.waitForExistence(timeout: 12))
        capture("Pages")
        third.tap()
        XCTAssertTrue(page.wait(for: \.label, toEqual: "跳至页码，当前第 3 页", timeout: 12))
        app.buttons["readerClose"].tap()
        XCTAssertTrue(open.waitForExistence(timeout: 8))
        app.terminate()
        app.launch()
        openDownloads(in: app)
        let copy = app.descendants(matching: .any).matching(identifier: "offline-acl-2023-short.133").firstMatch
        XCTAssertTrue(copy.waitForExistence(timeout: 10))
        capture("Downloads")
        copy.press(forDuration: 1.0)
        let inspect = app.buttons["checkPDFLink"]
        XCTAssertTrue(inspect.waitForExistence(timeout: 15))
        inspect.tap()
        let exactTitle = app.descendants(matching: .any).matching(identifier: "titleMatches").firstMatch
        XCTAssertTrue(exactTitle.waitForExistence(timeout: 60))
        XCTAssertFalse(app.buttons["confirmPDFImport"].isEnabled)
        capture("PDFKit title match")
        app.buttons["cancelPDFImport"].tap()
        XCTAssertTrue(exactTitle.waitForNonExistence(timeout: 15))
        copy.tap()
        XCTAssertTrue(page.waitForExistence(timeout: 10))
        XCTAssertEqual(page.label, "跳至页码，当前第 3 页")
        expectVisiblePage(3, in: app)
        capture("Reopened PDF")
        // Both columns on page one contain this word, with different
        // line breaks. Return to the saved occurrence after relaunch.
        let options = app.buttons["readerOptions"]
        XCTAssertTrue(options.wait(for: \.isEnabled, toEqual: true, timeout: 12))
        options.tap()
        let notes = app.buttons["笔记与标签"]
        XCTAssertTrue(notes.waitForExistence(timeout: 12))
        notes.tap()
        let passage = app.buttons["returnExcerpt-1"]
        XCTAssertTrue(passage.waitForExistence(timeout: 12))
        let reading = app.descendants(matching: .any).matching(identifier: "notePreview").firstMatch
        XCTAssertTrue(reading.waitForExistence(timeout: 8))
        XCTAssertEqual(reading.label, "【原文第 1 页】\n“\(printed)”")
        XCTAssertTrue(app.buttons["编辑笔记"].isHittable)
        capture("Anchored excerpt")
        passage.tap()
        XCTAssertTrue(page.wait(for: \.label, toEqual: "跳至页码，当前第 1 页", timeout: 15))
        expectVisiblePage(1, in: app)
        XCTAssertTrue(quote.waitForExistence(timeout: 12))
        XCTAssertEqual(quote.value as? String, printed)
        capture("Restored excerpt")
        XCTAssertTrue(back.waitForExistence(timeout: 12))
        back.tap()
        XCTAssertTrue(page.wait(for: \.label, toEqual: "跳至页码，当前第 3 页", timeout: 12))
        expectVisiblePage(3, in: app)
        page.tap()
        let index = app.buttons["章节"]
        XCTAssertTrue(index.waitForExistence(timeout: 15))
        index.tap()
        let heading = app.buttons["section-0"]
        XCTAssertTrue(heading.waitForExistence(timeout: 45))
        capture("Sections")
        heading.tap()
        XCTAssertTrue(page.wait(for: \.label, toEqual: "跳至页码，当前第 1 页", timeout: 15))
        XCTAssertTrue(back.waitForExistence(timeout: 12))
        back.tap()
        XCTAssertTrue(page.wait(for: \.label, toEqual: "跳至页码，当前第 3 页", timeout: 12))
        expectVisiblePage(3, in: app)
        for (mode, entry, target, attachment) in [
            ("图表", "table-0", 4, "Tables"),
            ("公式", "equation-0", 2, "Equations")
        ] {
            page.tap()
            let group = app.buttons[mode]
            XCTAssertTrue(group.waitForExistence(timeout: 15))
            group.tap()
            let first = app.buttons[entry]
            XCTAssertTrue(first.waitForExistence(timeout: 45))
            capture(attachment)
            first.tap()
            XCTAssertTrue(page.wait(for: \.label, toEqual: "跳至页码，当前第 \(target) 页", timeout: 15))
            expectVisiblePage(target, in: app)
            capture("Jump to \(attachment)")
            XCTAssertTrue(back.waitForExistence(timeout: 12))
            back.tap()
            XCTAssertTrue(page.wait(for: \.label, toEqual: "跳至页码，当前第 3 页", timeout: 12))
        }
        app.buttons["readerClose"].tap()
    }

    func testTranslatedEditions() throws {
        try translatedEditions("acl-2025-long.502", range: 4...7, pages: 4)
    }

    func testFullTranslation() throws {
        try translatedEditions("acl-2023-short.44", range: nil, pages: 12)
    }

    private func translatedEditions(_ paper: String, range: ClosedRange<Int>?, pages: Int) throws {
        let app = launch()
        let start = range?.lowerBound ?? 1
        let scope = range.map { " · 原文第 \($0.lowerBound)–\($0.upperBound) 页" } ?? ""
        let name = range == nil ? "Full" : "Partial"
        func read() {
            let field = app.searchFields.firstMatch
            XCTAssertTrue(field.waitForExistence(timeout: 20))
            type(paper, in: field, app: app)
            let hit = app.descendants(matching: .any).matching(identifier: "hit-" + paper).firstMatch
            XCTAssertTrue(hit.waitForExistence(timeout: 25), "Expected \(paper) after entering its identifier")
            XCTAssertFalse(app.descendants(matching: .any)["searching"].exists)
            hit.tap()
            let open = app.buttons["openPDF"]
            XCTAssertTrue(open.waitForExistence(timeout: 15))
            open.tap()
        }
        func expect(_ edition: String, page: Int, source: Int) {
            let state = NSPredicate(format: "identifier == 'readerPage' AND value == %@",
                                    "\(edition)，原文第 \(source) 页")
            let current = app.buttons.matching(state).firstMatch
            XCTAssertTrue(current.waitForExistence(timeout: 25))
            XCTAssertEqual(current.label, "跳至页码，当前第 \(page) 页")
            expectVisiblePage(page, in: app)
        }
        func choose(_ label: String) {
            let menu = app.buttons["readerEditions"]
            XCTAssertTrue(menu.waitForExistence(timeout: 12))
            menu.tap()
            let choice = app.buttons.matching(NSPredicate(format: "identifier != 'readerColumn' AND label == %@", label)).firstMatch
            XCTAssertTrue(choice.waitForExistence(timeout: 12))
            choice.tap()
        }
        read()
        expect("原文", page: 1, source: 1)
        choose(range == nil ? "译文" : "译文 · 跳至原文第 \(start) 页")
        expect("译文", page: 1, source: start)
        capture(name + " translation")
        app.buttons["readerNext"].tap()
        expect("译文", page: 2, source: start + 1)
        choose("双语对照" + scope)
        expect("双语对照", page: 2, source: start + 1)
        let flip = app.buttons["readerFlip"]
        XCTAssertTrue(flip.wait(for: \.label, toEqual: "看原文", timeout: 12))
        capture(name + " bilingual translation")
        flip.tap()
        XCTAssertTrue(flip.wait(for: \.label, toEqual: "看译文", timeout: 12))
        capture(name + " bilingual original")
        if range == nil {
            XCTAssertEqual(app.buttons["readerColumn"].label, "分栏阅读")
            panAcrossPage(in: app, toRight: true)
            XCTAssertTrue(flip.wait(for: \.label, toEqual: "看原文", timeout: 12))
            expect("双语对照", page: 2, source: start + 1)
            capture("Panned bilingual translation")
            flip.tap()
            XCTAssertTrue(flip.wait(for: \.label, toEqual: "看译文", timeout: 12))
            expect("双语对照", page: 2, source: start + 1)
        }
        if range != nil {
            app.buttons["readerFind"].tap()
            let find = app.searchFields.firstMatch
            XCTAssertTrue(find.waitForExistence(timeout: 10))
            type("prompt", in: find, app: app)
            let hit = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'pdfHit-1-'")).firstMatch
            XCTAssertTrue(hit.waitForExistence(timeout: 15))
            XCTAssertTrue(hit.label.contains("原文第 \(start) 页"), hit.label)
            XCTAssertTrue(hit.label.lowercased().contains("prompt"), hit.label)
            capture("Partial search results")
            hit.tap()
            expect("双语对照", page: 1, source: start)
            let selection = app.buttons["excerpt"]
            XCTAssertTrue(selection.waitForExistence(timeout: 10))
            let selected = try XCTUnwrap(selection.value as? String)
            XCTAssertEqual(selected.lowercased().trimmingCharacters(in: .whitespacesAndNewlines), "prompt")
            capture("Partial search selection")
            let back = app.buttons["readerBack"]
            XCTAssertTrue(back.waitForExistence(timeout: 12))
            back.tap()
            expect("双语对照", page: 2, source: start + 1)
        }
        choose("原文")
        expect("原文", page: start + 1, source: start + 1)
        capture(name + " source location")
        choose("译文" + scope)
        expect("译文", page: 2, source: start + 1)
        app.buttons["readerClose"].tap()
        let saved = app.descendants(matching: .any).matching(identifier: "preferredPDF").firstMatch
        XCTAssertTrue(saved.waitForExistence(timeout: 12))
        let mapped = range == nil ? "" : " · 原文第 \(start + 1) 页"
        XCTAssertTrue(saved.wait(for: \.label, toEqual: "译文 · 第 2 / \(pages) 页" + mapped + " · 可离线阅读", timeout: 15))
        let files = app.buttons["文件选项"]
        XCTAssertTrue(files.waitForExistence(timeout: 10))
        files.tap()
        let resume = app.buttons["译文" + scope + " · 第 2 页"]
        XCTAssertTrue(resume.waitForExistence(timeout: 10))
        capture(name + " downloaded editions")
        resume.tap()
        expect("译文", page: 2, source: start + 1)
        app.buttons["readerClose"].tap()
        XCTAssertTrue(saved.waitForExistence(timeout: 12))
        app.terminate()
        app.launch()
        openDownloads(in: app)
        let offline = app.buttons["offline-" + paper + "-monolingual"]
        XCTAssertTrue(offline.waitForExistence(timeout: 12))
        XCTAssertTrue(offline.label.contains("译文" + scope), offline.label)
        XCTAssertTrue(offline.label.contains("第 2 / \(pages) 页" + mapped), offline.label)
        capture(name + " downloads")
        offline.tap()
        expect("译文", page: 2, source: start + 1)
        app.buttons["readerClose"].tap()
        XCTAssertTrue(offline.waitForExistence(timeout: 12))
        app.terminate()
        app.launch()
        read()
        expect("译文", page: 2, source: start + 1)
        capture(name + " translation resumed")
        let options = app.buttons["readerOptions"]
        XCTAssertTrue(options.waitForExistence(timeout: 12))
        options.tap()
        let review = app.buttons["译稿核对"]
        XCTAssertTrue(review.waitForExistence(timeout: 12))
        review.tap()
        let coverage = app.descendants(matching: .any).matching(identifier: "reviewCoverage").firstMatch
        XCTAssertTrue(coverage.waitForExistence(timeout: 12))
        XCTAssertEqual(coverage.value as? String, "\(pages) / \(pages)")
        let position = app.descendants(matching: .any).matching(identifier: "reviewPosition").firstMatch
        XCTAssertTrue(position.waitForExistence(timeout: 12))
        XCTAssertEqual(position.label, "译文第 2 页" + (start == 1 ? "" : " · 原文第 \(start + 1) 页"))
        let first = app.descendants(matching: .any).matching(identifier: "reviewReason").firstMatch
        let here = first.exists && first.label.hasPrefix("本页 · ")
        capture(name + " offline review_" + (here ? "current" : "other"))
        // Follow the actual report. A fully checked edition need not
        // have any page findings. Never manufacture one to check a jump.
        let target = app.buttons.matching(NSPredicate(
            format: "identifier BEGINSWITH 'reviewSource-' AND identifier != %@", "reviewSource-\(start + 1)"
        )).firstMatch
        if target.exists {
            let original = try XCTUnwrap(Int(target.identifier.dropFirst("reviewSource-".count)))
            XCTAssertTrue((start..<(start + pages)).contains(original))
            target.tap()
            expect("译文", page: original - start + 1, source: original)
            capture(name + " review page \(original)")
            let back = app.buttons["readerBack"]
            XCTAssertTrue(back.waitForExistence(timeout: 12))
            back.tap()
            expect("译文", page: 2, source: start + 1)
        } else {
            app.buttons["closeReview"].tap()
            XCTAssertTrue(coverage.waitForNonExistence(timeout: 12))
        }
        app.buttons["readerClose"].tap()
        XCTAssertTrue(saved.waitForExistence(timeout: 15))
    }

    func testVerifyLocalInstallation() throws {
        let app = launch()
        let settings = app.buttons["account"]
        XCTAssertTrue(settings.waitForExistence(timeout: 15))
        settings.tap()
        let check = app.descendants(matching: .any).matching(identifier: "localCheck").firstMatch
        XCTAssertTrue(check.waitForExistence(timeout: 12))
        if !check.isHittable { app.swipeUp() }
        capture("Account")
        check.tap()
        let start = app.buttons["checkLocal"]
        XCTAssertTrue(start.waitForExistence(timeout: 12))
        if !start.isHittable { app.swipeUp() }
        start.tap()
        app.swipeUp()
        let passed = app.descendants(matching: .any).matching(identifier: "checkPassed").firstMatch
        XCTAssertTrue(passed.waitForExistence(timeout: 90))
        capture("Offline verification")
        let remember = app.buttons["rememberCheck"]
        if !remember.exists || !remember.isHittable { app.swipeUp() }
        XCTAssertTrue(remember.waitForExistence(timeout: 15))
        if !remember.isHittable { app.swipeUp() }
        XCTAssertTrue(remember.wait(for: \.isEnabled, toEqual: true, timeout: 10))
        remember.tap()
        let saved = app.descendants(matching: .any).matching(identifier: "comparisonSaved").firstMatch
        if !saved.waitForExistence(timeout: 5) || !saved.isHittable { app.swipeUp() }
        XCTAssertTrue(saved.waitForExistence(timeout: 12))
        capture("Upgrade comparison")
        let measure = app.buttons["measureCatalog"]
        // Bring the last section and its footer into view while the list
        // is still. The first result replaces part of the footer's space.
        app.swipeUp()
        XCTAssertTrue(measure.waitForExistence(timeout: 15))
        XCTAssertTrue(measure.wait(for: \.isHittable, toEqual: true, timeout: 10))
        measure.tap()
        // Scrolling as the progress rows disappear and the results arrive
        // can stall XCTest's accessibility snapshot during the list update.
        let first = app.descendants(matching: .any).matching(identifier: "firstMeasurement").firstMatch
        XCTAssertTrue(first.waitForExistence(timeout: 150))
        let share = app.descendants(matching: .any).matching(identifier: "shareMeasurements").firstMatch
        app.swipeUp()
        XCTAssertTrue(share.waitForExistence(timeout: 12))
        XCTAssertTrue(share.wait(for: \.isHittable, toEqual: true, timeout: 10))
        capture("Fixed query timings")
    }
}
