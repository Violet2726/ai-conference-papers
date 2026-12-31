import XCTest

@MainActor
final class PapersUITests: XCTestCase {
    func capture(_ name: String) {
        let image = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        image.name = name
        image.lifetime = .keepAlways
        add(image)
    }

    func testSearchAndEvidence() throws {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-AppleLanguages", "(zh-Hans)", "-AppleLocale", "zh_CN"]
        app.launch()
        let field = app.searchFields.firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 20))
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
}
