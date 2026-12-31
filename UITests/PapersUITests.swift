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
        field.tap()
        field.typeText("acl-2023-short.133")
        let row = app.descendants(matching: .any).matching(identifier: "hit-acl-2023-short.133").firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 25))
        capture("Exact match")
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
        field.tap()
        field.typeText("aaai-2023-25070")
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
        tag.tap()
        tag.typeText("Agents")
        app.buttons["addTag"].tap()
        XCTAssertTrue(app.buttons["tag-Agents"].waitForExistence(timeout: 8))
        note.tap()
        note.typeText("Ad hoc teamwork")
        capture("Note")
        let done = app.buttons["finishNote"]
        XCTAssertTrue(done.waitForExistence(timeout: 10))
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
        field.tap()
        field.typeText("acl-2023-short.133")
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
        find.tap()
        // The publisher wraps this word across lines on page one.
        find.typeText("typically")
        let hit = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'pdfHit-'")).firstMatch
        XCTAssertTrue(hit.waitForExistence(timeout: 15))
        capture("Find")
        hit.tap()
        let quote = app.buttons["excerpt"]
        XCTAssertTrue(quote.waitForExistence(timeout: 10))
        capture("Wrapped selection")
        quote.tap()
        XCTAssertTrue(quote.waitForNonExistence(timeout: 8))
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
