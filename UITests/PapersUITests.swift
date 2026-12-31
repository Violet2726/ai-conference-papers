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
        // Activating iOS 26's tab-bar search field animates a replacement
        // text field. Wait for a keyboard, then type into the focused app.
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

    func testSearchAndEvidence() throws {
        let app = launch()
        let field = app.searchFields.firstMatch
        capture("Catalog")
        type("acl-2023-short.133", in: field, app: app)
        let row = app.descendants(matching: .any).matching(identifier: "hit-acl-2023-short.133").firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 25))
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
        app.buttons["addTag"].tap()
        XCTAssertTrue(app.buttons["tag-Agents"].waitForExistence(timeout: 8))
        type("Ad hoc teamwork", in: note, app: app)
        XCTAssertTrue(app.textViews.matching(NSPredicate(format: "identifier == 'note' AND value == 'Ad hoc teamwork'")).firstMatch.waitForExistence(timeout: 12))
        capture("Note")
        let done = app.buttons["finishNote"]
        XCTAssertTrue(done.waitForExistence(timeout: 10))
        XCTAssertTrue(done.wait(for: \.isEnabled, toEqual: true, timeout: 12))
        done.tap()
        XCTAssertTrue(note.waitForNonExistence(timeout: 8))
        app.terminate()
        app.launch()
        let library = app.tabBars.buttons["书库"]
        XCTAssertTrue(library.waitForExistence(timeout: 20))
        library.tap()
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
        XCTAssertTrue(column.waitForExistence(timeout: 15))
        capture("Left column")
        app.buttons["readerNext"].tap()
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "identifier == 'readerColumn' AND value == '右栏'"))
            .firstMatch.waitForExistence(timeout: 8))
        capture("Right column")
        app.buttons["readerFind"].tap()
        let find = app.searchFields.firstMatch
        XCTAssertTrue(find.waitForExistence(timeout: 10))
        // The publisher wraps this word across lines on page one.
        type("typically", in: find, app: app)
        let hit = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'pdfHit-'")).firstMatch
        XCTAssertTrue(hit.waitForExistence(timeout: 15))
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
        priorHit.tap()
        XCTAssertTrue(nextHit.wait(for: \.isEnabled, toEqual: true, timeout: 12))
        XCTAssertTrue(quote.waitForExistence(timeout: 10))
        quote.tap()
        XCTAssertTrue(quote.waitForNonExistence(timeout: 8))
        let back = app.buttons["readerBack"]
        XCTAssertTrue(back.waitForExistence(timeout: 10))
        back.tap()
        XCTAssertTrue(page.wait(for: \.label, toEqual: "跳至页码，当前第 2 页", timeout: 12))
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "identifier == 'readerColumn' AND value == '右栏'"))
            .firstMatch.waitForExistence(timeout: 12))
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
        let library = app.tabBars.buttons["书库"]
        XCTAssertTrue(library.waitForExistence(timeout: 20))
        library.tap()
        let downloads = app.descendants(matching: .any).matching(identifier: "downloads").firstMatch
        XCTAssertTrue(downloads.waitForExistence(timeout: 10))
        downloads.tap()
        let copy = app.descendants(matching: .any).matching(identifier: "offline-acl-2023-short.133").firstMatch
        XCTAssertTrue(copy.waitForExistence(timeout: 10))
        capture("Downloads")
        copy.tap()
        XCTAssertTrue(page.waitForExistence(timeout: 10))
        XCTAssertEqual(page.label, "跳至页码，当前第 3 页")
        capture("Reopened PDF")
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
        app.buttons["readerClose"].tap()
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
    }
}
