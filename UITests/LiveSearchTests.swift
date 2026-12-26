import AppKit
import CryptoKit
import ImageIO
import XCTest

/// Opt-in app UI tests. The app must be built with the isolated test bundle ID.
final class LiveSearchTests: XCTestCase {
    var root = URL(fileURLWithPath: "/private/tmp/ImageCollector-public-live-check")

    @MainActor
    private func capture(_ app: XCUIApplication, _ name: String) {
        let screenshot = XCTAttachment(screenshot: app.windows.firstMatch.screenshot())
        screenshot.name = name; screenshot.lifetime = .keepAlways; add(screenshot)
        let tree = XCTAttachment(string: app.windows.firstMatch.debugDescription)
        tree.name = name + " accessibility"; tree.lifetime = .keepAlways; add(tree)
    }

    @MainActor
    private func replace(_ field: XCUIElement, _ text: String) {
        XCTAssertTrue(field.waitForExistence(timeout: 10))
        if (field.value as? String) == text { return }
        field.click(); field.typeKey("a", modifierFlags: .command); field.typeText(text)
        field.typeKey(XCUIKeyboardKey.tab.rawValue, modifierFlags: [])
    }

    private func reports() -> [URL] {
        let runs = root.appendingPathComponent("cache/runs")
        return ((try? FileManager.default.contentsOfDirectory(at: runs, includingPropertiesForKeys: nil)) ?? [])
            .map { $0.appendingPathComponent("results.json") }.filter { FileManager.default.fileExists(atPath: $0.path) }
    }

    @MainActor
    func testLiveGeneralSearchWithChosenDestination() throws {
        try runLiveSearch(mode: "一般キーワード", query: "Mount Fuji Wikimedia Commons", useDefault: false)
    }

    @MainActor
    func testLivePersonSearchWithDefaultDestination() throws {
        try runLiveSearch(mode: "人物", query: "Albert Einstein", useDefault: true)
    }

    @MainActor
    func testHeadlessLiveGeneralSearch() throws {
        try runLiveSearch(mode: "一般キーワード", query: "Mount Fuji Wikimedia Commons", useDefault: false, headless: true)
    }

    @MainActor
    func testHeadlessLivePersonSearch() throws {
        try runLiveSearch(mode: "人物", query: "Albert Einstein", useDefault: true, headless: true)
    }

    @MainActor
    func testSharedHistoryLimitSettingsPersistAfterRelaunch() throws {
        continueAfterFailure = false
        let targetID = Bundle(for: Self.self).object(forInfoDictionaryKey: "ImageCollectorTestApplicationIdentifier") as? String
        guard ["test.imagecollector.public.live", "test.imagecollector.public.history-settings"].contains(targetID ?? "") else {
            throw XCTSkip("Use an isolated test app")
        }
        let app = XCUIApplication()
        app.launchArguments = ["-AppleLanguages", "(ja)", "-AppleLocale", "ja_JP"]
        app.launch()
        defer { app.terminate() }
        XCTAssertTrue(app.windows["main"].waitForExistence(timeout: 15))
        for limit in ["200", "3"] {
            app.buttons["検索設定"].click()
            let field = app.textFields["historyLimitField"]
            replace(field, limit)
            XCTAssertEqual(field.value as? String, limit)
            app.buttons["完了"].click()
            app.typeKey("q", modifierFlags: .command)
            XCTAssertTrue(app.wait(for: .notRunning, timeout: 10))
            app.launch()
            XCTAssertTrue(app.windows["main"].waitForExistence(timeout: 15))
            app.buttons["検索設定"].click()
            XCTAssertEqual(field.value as? String, limit)
            app.buttons["完了"].click()
        }
    }

    @MainActor
    func testWindowFrameAndSidebarRestoreAfterRelaunch() throws {
        continueAfterFailure = false
        let targetID = Bundle(for: Self.self).object(forInfoDictionaryKey: "ImageCollectorTestApplicationIdentifier") as? String
        guard targetID == "test.imagecollector.public.live" else { throw XCTSkip("Use scripts/test-live.sh with an isolated app") }
        let app = XCUIApplication()
        app.launchArguments = ["-AppleLanguages", "(ja)", "-AppleLocale", "ja_JP"]
        app.launch()
        defer { app.terminate() }
        let window = app.windows["main"]
        XCTAssertTrue(window.waitForExistence(timeout: 15))
        if !app.textFields["queryField"].exists { app.buttons["toggleSidebar"].click() }
        let initial = window.frame
        let rightEdge = window.coordinate(withNormalizedOffset: CGVector(dx: 1, dy: 0.5)).withOffset(CGVector(dx: -1, dy: 0))
        rightEdge.click(forDuration: 0.1, thenDragTo: rightEdge.withOffset(CGVector(dx: initial.width > 1160 ? -100 : 100, dy: 0)))
        XCTAssertGreaterThan(abs(window.frame.width - initial.width), 40)
        let bottomEdge = window.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 1)).withOffset(CGVector(dx: 0, dy: -1))
        bottomEdge.click(forDuration: 0.1, thenDragTo: bottomEdge.withOffset(CGVector(dx: 0, dy: initial.height > 790 ? -80 : 80)))
        XCTAssertGreaterThan(abs(window.frame.height - initial.height), 40)
        let title = window.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0)).withOffset(CGVector(dx: 0, dy: 15))
        title.click(forDuration: 0.1, thenDragTo: title.withOffset(CGVector(dx: initial.midX < (NSScreen.main?.visibleFrame.midX ?? initial.midX) ? 30 : -30, dy: 0)))
        let expected = window.frame
        XCTAssertGreaterThan(abs(expected.minX - initial.minX), 10)
        app.buttons["toggleSidebar"].click()
        XCTAssertFalse(app.textFields["queryField"].exists)
        capture(app, "Window geometry before relaunch")
        app.terminate()
        app.launch()
        XCTAssertTrue(window.waitForExistence(timeout: 15))
        let actual = window.frame
        XCTAssertEqual(actual.minX, expected.minX, accuracy: 3)
        XCTAssertEqual(actual.minY, expected.minY, accuracy: 3)
        XCTAssertEqual(actual.width, expected.width, accuracy: 3)
        XCTAssertEqual(actual.height, expected.height, accuracy: 3)
        XCTAssertFalse(app.textFields["queryField"].exists)
        app.buttons["toggleSidebar"].click()
        XCTAssertTrue(app.textFields["queryField"].waitForExistence(timeout: 5))
        capture(app, "Window geometry restored")
    }

    @MainActor
    func testTitleBarDoubleClickMaximizeAndRestoreAfterRelaunch() throws {
        continueAfterFailure = false
        let targetID = Bundle(for: Self.self).object(forInfoDictionaryKey: "ImageCollectorTestApplicationIdentifier") as? String
        guard targetID == "test.imagecollector.public.live" else { throw XCTSkip("Use an isolated test app") }
        let app = XCUIApplication()
        app.launchArguments = ["-AppleLanguages", "(ja)", "-AppleLocale", "ja_JP"]
        app.launch()
        defer { app.terminate() }
        let window = app.windows["main"]
        XCTAssertTrue(window.waitForExistence(timeout: 15))
        let rightEdge = window.coordinate(withNormalizedOffset: CGVector(dx: 1, dy: 0.5)).withOffset(CGVector(dx: -1, dy: 0))
        rightEdge.click(forDuration: 0.1, thenDragTo: rightEdge.withOffset(CGVector(dx: 1180 - window.frame.width, dy: 0)))
        let bottomEdge = window.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 1)).withOffset(CGVector(dx: 0, dy: -1))
        bottomEdge.click(forDuration: 0.1, thenDragTo: bottomEdge.withOffset(CGVector(dx: 0, dy: 780 - window.frame.height)))
        let initial = window.frame
        window.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0)).withOffset(CGVector(dx: 0, dy: 15)).doubleClick()
        let maximized = window.frame
        print("WINDOW_BEFORE: \(initial), MAXIMIZED: \(maximized)")
        XCTAssertGreaterThan(maximized.width, initial.width + 40)
        XCTAssertGreaterThan(maximized.height, initial.height + 40)
        XCTAssertEqual(maximized.width, try XCTUnwrap(NSScreen.main).visibleFrame.width, accuracy: 3)
        XCTAssertEqual(maximized.height, try XCTUnwrap(NSScreen.main).visibleFrame.height, accuracy: 3)
        capture(app, "Maximized window before normal quit")
        app.typeKey("q", modifierFlags: .command)
        XCTAssertTrue(app.wait(for: .notRunning, timeout: 10))
        app.launch()
        XCTAssertTrue(window.waitForExistence(timeout: 15))
        let restored = window.frame
        print("WINDOW_RESTORED: \(restored)")
        XCTAssertEqual(restored.minX, maximized.minX, accuracy: 3)
        XCTAssertEqual(restored.minY, maximized.minY, accuracy: 3)
        XCTAssertEqual(restored.width, maximized.width, accuracy: 3)
        XCTAssertEqual(restored.height, maximized.height, accuracy: 3)
        capture(app, "Maximized window restored after normal quit")
        window.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0)).withOffset(CGVector(dx: 0, dy: 15)).doubleClick()
        XCTAssertEqual(window.frame.width, initial.width, accuracy: 3)
        XCTAssertEqual(window.frame.height, initial.height, accuracy: 3)
        app.typeKey("q", modifierFlags: .command)
        XCTAssertTrue(app.wait(for: .notRunning, timeout: 10))
        app.launch()
        XCTAssertTrue(window.waitForExistence(timeout: 15))
        XCTAssertEqual(window.frame.minX, initial.minX, accuracy: 3)
        XCTAssertEqual(window.frame.minY, initial.minY, accuracy: 3)
        XCTAssertEqual(window.frame.width, initial.width, accuracy: 3)
        XCTAssertEqual(window.frame.height, initial.height, accuracy: 3)
        capture(app, "Normal window restored after second relaunch")
    }

    @MainActor
    func testDeterministicDuplicateReview() throws {
        continueAfterFailure = false
        let targetID = Bundle(for: Self.self).object(forInfoDictionaryKey: "ImageCollectorTestApplicationIdentifier") as? String
        guard targetID == "test.imagecollector.public.live" else { throw XCTSkip("Use scripts/test-duplicates.sh") }
        let work = URL(fileURLWithPath: "/private/tmp/ImageCollector-public-duplicate-review-check")
        guard FileManager.default.fileExists(atPath: work.appendingPathComponent("enabled").path),
              FileManager.default.isExecutableFile(atPath: work.appendingPathComponent("fixture-python").path) else {
            throw XCTSkip("Prepare fixtures with scripts/test-duplicates.sh")
        }
        let app = XCUIApplication()
        app.launchEnvironment["IMAGE_COLLECTOR_CACHE"] = work.appendingPathComponent("cache").path
        app.launchEnvironment["DUPLICATE_REVIEW_ROOT"] = work.path
        // The fixture replaces the engine through the development override, not saved settings.
        app.launchEnvironment["IMAGE_COLLECTOR_PYTHON"] = work.appendingPathComponent("fixture-python").path
        // scripts/test-duplicates.sh passes IMAGE_COLLECTOR_UI_LANGUAGE=en to check the English screens.
        let english = ProcessInfo.processInfo.environment["IMAGE_COLLECTOR_UI_LANGUAGE"] == "en"
        func ui(_ japanese: String, _ englishText: String) -> String { english ? englishText : japanese }
        app.launchArguments = english ? ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"] : ["-AppleLanguages", "(ja)", "-AppleLocale", "ja_JP"]
        app.launch()
        addTeardownBlock { await MainActor.run { app.terminate() } }
        XCTAssertTrue(app.textFields["queryField"].waitForExistence(timeout: 15))

        func reports() -> Set<URL> {
            let runs = work.appendingPathComponent("cache/runs")
            return Set(((try? FileManager.default.contentsOfDirectory(at: runs, includingPropertiesForKeys: nil)) ?? [])
                .map { $0.appendingPathComponent("results.json") }.filter { FileManager.default.fileExists(atPath: $0.path) })
        }
        func begin(_ query: String) {
            replace(app.textFields["queryField"], query)
            XCTAssertEqual(app.textFields["queryField"].value as? String, query)
            app.buttons["startSearch"].click()
            XCTAssertTrue(app.textFields["searchDestination"].waitForExistence(timeout: 10))
            print("FIXTURE_DESTINATION:", String(describing: app.textFields["searchDestination"].value))
            capture(app, "Fixture destination " + query)
            app.buttons["confirmSearchDestination"].click()
        }
        var checkedZoom = false
        var resizedDetailsHeight: CGFloat = 0
        func assertImageCentered() {
            let canvas = app.scrollViews["reviewCanvas"].frame
            let image = app.images["reviewImage"].frame
            print("ZOOM_GEOMETRY:", image, "CANVAS:", canvas)
            XCTAssertEqual(image.midX, canvas.midX, accuracy: 3)
            XCTAssertEqual(image.midY, canvas.midY, accuracy: 3)
        }
        func checkZoomCenter(_ screenshot: String) {
            let canvas = app.scrollViews["reviewCanvas"]
            app.buttons["zoomIn"].click()
            app.buttons["zoomIn"].click()
            assertImageCentered()
            canvas.scroll(byDeltaX: 150, deltaY: 0)
            XCTAssertGreaterThan(abs(app.images["reviewImage"].frame.midX - canvas.frame.midX), 30)
            app.buttons["zoomIn"].click()
            assertImageCentered()
            capture(app, screenshot)
            canvas.scroll(byDeltaX: 0, deltaY: 150)
            XCTAssertGreaterThan(abs(app.images["reviewImage"].frame.midY - canvas.frame.midY), 30)
            app.buttons["zoomOut"].click()
            assertImageCentered()
            app.buttons["zoomOut"].click()
            app.buttons["zoomOut"].click()
            assertImageCentered()
        }
        func checkComparisonZoomReset(from label: String) {
            let canvas = app.scrollViews["reviewCanvas"]
            let fitted = app.images["reviewImage"].frame
            app.radioButtons[label].click()
            app.buttons["zoomIn"].click()
            app.buttons["zoomIn"].click()
            XCTAssertGreaterThan(app.images["reviewImage"].frame.height, canvas.frame.height)
            canvas.scroll(byDeltaX: 150, deltaY: 150)
            app.radioButtons[ui("重複比較", "Compare Duplicates")].click()
            let restored = app.images["reviewImage"].frame
            XCTAssertEqual(restored.width, fitted.width, accuracy: 3)
            XCTAssertEqual(restored.height, fitted.height, accuracy: 3)
            assertImageCentered()
        }
        func expectReview(_ title: String, comparison: Bool, screenshot: String? = nil) {
            let available = app.buttons["saveCandidate"].waitForExistence(timeout: 15)
            if !available {
                capture(app, "Fixture review failed to appear")
                print("FIXTURE_REVIEW_ERROR:", app.windows.firstMatch.debugDescription)
            }
            XCTAssertTrue(available)
            XCTAssertTrue(app.staticTexts[title].firstMatch.waitForExistence(timeout: 5))
            let compare = app.radioButtons[ui("重複比較", "Compare Duplicates")]
            XCTAssertEqual(compare.exists, comparison)
            if comparison {
                XCTAssertEqual((compare.value as? NSNumber)?.intValue, 1, "Comparison should be selected automatically")
                if !checkedZoom { checkZoomCenter("Centered comparison zoom") }
                let board = app.scrollViews["reviewCanvas"].screenshot().pngRepresentation
                app.radioButtons[ui("元画像", "Original")].click()
                XCTAssertNotEqual(app.scrollViews["reviewCanvas"].screenshot().pngRepresentation, board)
                if !checkedZoom { checkZoomCenter("Centered original image zoom"); checkedZoom = true }
                compare.click()
                XCTAssertEqual((compare.value as? NSNumber)?.intValue, 1)
                XCTAssertTrue(app.staticTexts[ui("類似画像あり・比較してから選択してください", "Similar images found · Compare before choosing")].exists)
                checkComparisonZoomReset(from: ui("元画像", "Original"))
                for label in ["EXISTING 1", "EXCLUDED 1"] where app.radioButtons[label].exists {
                    checkComparisonZoomReset(from: label)
                }
                if let screenshot {
                    let details = app.scrollViews["reviewDetails"]
                    if !details.exists { app.buttons["toggleReviewDetails"].click() }
                    XCTAssertTrue(details.waitForExistence(timeout: 5))
                    // SwiftUI exposes the text as the element's value; its label is empty.
                    let questionText = details.staticTexts.firstMatch
                    let question = (questionText.value as? String).flatMap { $0.isEmpty ? nil : $0 } ?? questionText.label
                    XCTAssertFalse(question.isEmpty)
                    XCTAssertFalse(question.contains("掲載ページは別タブで確認できます。"))
                    XCTAssertFalse(question.contains("採用条件に合う画像なら"))
                    if english {
                        // The original engine's Japanese explanation is shown translated, with the values kept.
                        XCTAssertTrue(question.hasPrefix("Search term: "), question)
                        XCTAssertTrue(question.contains("\nImage size: ") && question.contains("\nSource: "), question)
                        XCTAssertFalse(question.contains("左端のNEW") || question.contains("チェック済み"), question)
                    }
                    if resizedDetailsHeight == 0 {
                        let canvas = app.scrollViews["reviewCanvas"]
                        let initialCanvasHeight = canvas.frame.height
                        let initialDetailsHeight = details.frame.height
                        let divider = app.descendants(matching: .any)["reviewDetailsDivider"].firstMatch
                        XCTAssertTrue(divider.exists)
                        var handle = divider.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
                        handle.click(forDuration: 0.1, thenDragTo: handle.withOffset(CGVector(dx: 0, dy: 40)))
                        XCTAssertEqual(details.frame.height, initialDetailsHeight - 40, accuracy: 3)
                        XCTAssertEqual(canvas.frame.height, initialCanvasHeight + 40, accuracy: 3)
                        handle = divider.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
                        handle.click(forDuration: 0.1, thenDragTo: handle.withOffset(CGVector(dx: 0, dy: -80)))
                        XCTAssertEqual(details.frame.height, initialDetailsHeight + 40, accuracy: 3)
                        resizedDetailsHeight = details.frame.height
                        app.buttons["toggleReviewDetails"].click()
                        app.buttons["toggleReviewDetails"].click()
                    }
                    XCTAssertEqual(details.frame.height, resizedDetailsHeight, accuracy: 3)
                    app.buttons["toggleSidebar"].click()
                    capture(app, screenshot)
                    app.buttons["toggleSidebar"].click()
                    app.buttons["toggleReviewDetails"].click()
                    let footer = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
                        app.buttons["saveCandidate"].frame.minY > app.windows.firstMatch.frame.maxY - 100
                    }, object: nil)
                    XCTAssertEqual(XCTWaiter.wait(for: [footer], timeout: 5), .completed)
                }
            }
        }
        func finished(since before: Set<URL>) throws -> [String: Any] {
            let ready = XCTNSPredicateExpectation(predicate: NSPredicate(format: "enabled == true"), object: app.buttons["startSearch"])
            let outcome = XCTWaiter.wait(for: [ready], timeout: 15)
            if outcome != .completed {
                capture(app, "Fixture run did not finish")
                print("FIXTURE_FINISH_ERROR:", app.windows.firstMatch.debugDescription)
            }
            XCTAssertEqual(outcome, .completed)
            let added = reports().subtracting(before)
            XCTAssertEqual(added.count, 1)
            let report = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: try XCTUnwrap(added.first))) as? [String: Any])
            XCTAssertEqual(report["complete"] as? Bool, true)
            return report
        }

        var before = reports()
        begin("Existing image check")
        expectReview("サイズ・圧縮違いの候補", comparison: true, screenshot: "Existing image comparison")
        let progress = app.staticTexts["searchProgress"]
        XCTAssertTrue(progress.exists, "Reviewing should keep a compact search progress line")
        let progressText = progress.value as? String ?? progress.label
        XCTAssertTrue(progressText.contains(ui("DuckDuckGo：", "DuckDuckGo: ")) && progressText.contains(ui("/ 12 件", "/ 12")), progressText)
        XCTAssertTrue(app.radioButtons["EXISTING 1"].exists)
        XCTAssertFalse(app.checkBoxes["replaceSmallerExisting"].exists, "A larger saved copy must not be offered for replacement")
        app.buttons["toggleReviewDetails"].click()
        app.buttons["excludeCandidate"].click()
        let existing = try finished(since: before)
        let existingResults = try XCTUnwrap(existing["results"] as? [[String: Any]])
        XCTAssertEqual(existingResults.map { $0["status"] as? String }, ["excluded", "excluded"])
        XCTAssertTrue((existingResults[0]["reason"] as? String ?? "").contains("SHA256"))
        XCTAssertEqual(existingResults[1]["decision"] as? String, "exclude")
        XCTAssertEqual((existingResults[1]["similar_matches"] as? [String])?.count, 1)
        XCTAssertEqual(existing["saved_count"] as? Int, 0)

        app.typeKey("q", modifierFlags: .command)
        XCTAssertTrue(app.wait(for: .notRunning, timeout: 15))
        app.launch()
        XCTAssertTrue(app.textFields["queryField"].waitForExistence(timeout: 15))
        let recent = app.descendants(matching: .any)["recentSearches"].firstMatch
        XCTAssertTrue(recent.waitForExistence(timeout: 5), "A started search should be offered again after relaunch")
        recent.click()
        let recentItem = app.menuItems[ui("Existing image check（一般キーワード）", "Existing image check (Keyword)")]
        XCTAssertTrue(recentItem.waitForExistence(timeout: 5))
        capture(app, "Recent searches menu")
        recentItem.click()
        XCTAssertEqual(app.textFields["queryField"].value as? String, "Existing image check")
        before = reports()
        begin("Excluded image check")
        expectReview("最初に除外する画像", comparison: false)
        XCTAssertTrue(app.scrollViews["reviewDetails"].exists, "Expanded details should survive relaunch")
        XCTAssertEqual(app.scrollViews["reviewDetails"].frame.height, resizedDetailsHeight, accuracy: 3)
        capture(app, "Resized details restored after relaunch")
        app.buttons["excludeCandidate"].click()
        expectReview("除外した画像の大きい版", comparison: true, screenshot: "Excluded image comparison")
        // ⌘Z reopens the last candidate the user decided (the automatic exclusion in between is skipped),
        // then returns to the candidate that was on screen.
        let undo = app.buttons["undoDecision"]
        XCTAssertTrue(undo.exists && undo.isEnabled)
        app.typeKey("z", modifierFlags: .command)
        XCTAssertTrue(app.staticTexts["undoBadge"].waitForExistence(timeout: 10))
        expectReview("最初に除外する画像", comparison: false)
        XCTAssertFalse(undo.exists, "A reopened candidate cannot be undone again before it is decided")
        XCTAssertEqual(app.staticTexts["runStatus"].value as? String ?? app.staticTexts["runStatus"].label, ui("取り消した候補です。もう一度選んでください", "Undone. Choose again"))
        capture(app, "Undo reopened the excluded candidate")
        app.buttons["excludeCandidate"].click()
        expectReview("除外した画像の大きい版", comparison: true)
        XCTAssertFalse(app.staticTexts["undoBadge"].exists)
        app.buttons["saveCandidate"].click()
        let excluded = try finished(since: before)
        let excludedResults = try XCTUnwrap(excluded["results"] as? [[String: Any]])
        XCTAssertEqual(excludedResults.map { $0["status"] as? String }, ["excluded", "excluded", "saved", "excluded"])
        XCTAssertTrue((excludedResults[1]["reason"] as? String ?? "").contains("今回除外した画像と同じ写真"))
        XCTAssertEqual(excludedResults[0]["reason"] as? String, ui("取り消し後に除外", "Skipped after undo"))
        XCTAssertEqual(excludedResults[0]["undone"] as? Bool, true)
        XCTAssertEqual((excludedResults[2]["rejected_matches"] as? [String])?.count, 1)
        XCTAssertTrue((excludedResults[3]["reason"] as? String ?? "").contains("SHA256"))
        XCTAssertEqual(excluded["saved_count"] as? Int, 1)
        XCTAssertEqual(excludedResults[2]["width"] as? Int, 1200)
        XCTAssertEqual(excludedResults[2]["height"] as? Int, 1600)

        app.typeKey("q", modifierFlags: .command)
        XCTAssertTrue(app.wait(for: .notRunning, timeout: 15))
        app.launch()
        XCTAssertTrue(app.textFields["queryField"].waitForExistence(timeout: 15))
        before = reports()
        begin("Similar candidate check")
        XCTAssertTrue(app.buttons["saveCandidate"].waitForExistence(timeout: 15))
        XCTAssertFalse(app.scrollViews["reviewDetails"].exists, "Collapsed details should survive relaunch")
        expectReview("一部の模様が異なる候補", comparison: true, screenshot: "Similar alternative comparison")
        app.buttons["saveCandidate"].click()
        let alternative = try finished(since: before)
        XCTAssertTrue(app.descendants(matching: .any)["savedThumbnail"].firstMatch.waitForExistence(timeout: 5))
        capture(app, "Saved thumbnail keeps aspect ratio")
        let alternativeResults = try XCTUnwrap(alternative["results"] as? [[String: Any]])
        XCTAssertEqual(alternativeResults.map { $0["status"] as? String }, ["saved", "excluded"])
        XCTAssertEqual((alternativeResults[0]["similar_matches"] as? [String])?.count, 1)
        XCTAssertTrue((alternativeResults[1]["reason"] as? String ?? "").contains("SHA256"))
        XCTAssertEqual(alternative["saved_count"] as? Int, 1)
        // The engine's frequent log lines are shown in the app's language; the report keeps them as written.
        let toggleLogs = app.descendants(matching: .any)["toggleLogs"].firstMatch
        toggleLogs.click()
        let logs = app.staticTexts["runLogs"]
        XCTAssertTrue(logs.waitForExistence(timeout: 5))
        let logText = logs.value as? String ?? logs.label
        XCTAssertTrue(logText.contains(ui("\n重複判定中…", "\nChecking for duplicates…")), logText)
        // This is a keyword search, so the start notice is the one written for keyword mode.
        XCTAssertTrue(logText.contains(ui("検索した内容に合う画像かどうか、掲載元も確認してから", "Before choosing Save, check that the image matches")), logText)
        XCTAssertFalse(logText.contains("ポスターや別人"), logText)
        XCTAssertTrue(logText.contains(ui("\n保存: ", "\nSaved: ")), logText)
        XCTAssertTrue(logText.contains(ui("除外: 既存・今回保存分とのSHA256完全一致", "Skipped: Identical to an image already saved (SHA-256 match)")), logText)
        if english {
            XCTAssertFalse(logText.contains("重複判定中"), logText)
            XCTAssertFalse(logText.contains("本人と掲載元"), logText)
            XCTAssertTrue(logText.contains("\nSaved 1 · Skipped 1\n"), logText)
        }
        capture(app, "Run log")
        toggleLogs.click()

        app.typeKey("q", modifierFlags: .command)
        XCTAssertTrue(app.wait(for: .notRunning, timeout: 15))
        app.launch()
        XCTAssertTrue(app.textFields["queryField"].waitForExistence(timeout: 15))
        before = reports()
        begin("Larger version check")
        expectReview("既存より大きい版", comparison: true)
        let existingTab = app.radioButtons["EXISTING 1"]
        XCTAssertTrue(existingTab.exists)
        let board = app.scrollViews["reviewCanvas"].screenshot().pngRepresentation
        existingTab.click()
        XCTAssertEqual((existingTab.value as? NSNumber)?.intValue, 1)
        XCTAssertNotEqual(app.scrollViews["reviewCanvas"].screenshot().pngRepresentation, board)
        XCTAssertTrue(app.staticTexts["600 × 800 px"].exists)
        capture(app, "Existing image shown at full size")
        let replaceBox = app.checkBoxes["replaceSmallerExisting"]
        XCTAssertTrue(replaceBox.exists)
        XCTAssertEqual((replaceBox.value as? NSNumber)?.intValue, 0, "Replacement must be off by default")
        replaceBox.click()
        capture(app, "Replace smaller existing checked")
        app.buttons["saveCandidate"].click()
        let larger = try finished(since: before)
        let largerResults = try XCTUnwrap(larger["results"] as? [[String: Any]])
        XCTAssertEqual(largerResults.map { $0["status"] as? String }, ["saved"])
        let replaced = try XCTUnwrap(largerResults[0]["replaced"] as? [[String: Any]])
        XCTAssertEqual(replaced.count, 1)
        let oldPath = try XCTUnwrap(replaced[0]["path"] as? String)
        XCTAssertTrue(oldPath.hasSuffix("過去の保存/既存_600x800.png"))
        XCTAssertFalse(FileManager.default.fileExists(atPath: oldPath))
        XCTAssertTrue(FileManager.default.fileExists(atPath: try XCTUnwrap(largerResults[0]["path"] as? String)))
        if let trashed = replaced[0]["trash_path"] as? String, trashed.contains("/.Trash/") {
            try? FileManager.default.removeItem(atPath: trashed)
        }
        capture(app, "Duplicate review checks completed")
    }

    @MainActor
    private func runLiveSearch(mode: String, query: String, useDefault: Bool, headless: Bool = false) throws {
        continueAfterFailure = false
        let targetID = Bundle(for: Self.self).object(forInfoDictionaryKey: "ImageCollectorTestApplicationIdentifier") as? String
        guard targetID == "test.imagecollector.public.live" else {
            throw XCTSkip("Use scripts/test-live.sh to build an isolated test app; production preferences must not be changed")
        }
        let app = XCUIApplication()
        if headless {
            root = URL(fileURLWithPath: "/private/tmp/ImageCollector-public-headless-check")
            app.launchEnvironment["IMAGE_COLLECTOR_HEADLESS"] = "1"
        }
        app.launchEnvironment["IMAGE_COLLECTOR_CACHE"] = root.appendingPathComponent("cache").path
        app.launchArguments = ["-AppleLanguages", "(ja)", "-AppleLocale", "ja_JP"]
        app.launch()
        defer { app.terminate() }
        XCTAssertTrue(app.textFields["queryField"].waitForExistence(timeout: 15))
        app.radioButtons[mode].click()
        replace(app.textFields["queryField"], query)
        app.buttons["検索設定"].click()
        XCTAssertFalse(app.popUpButtons["searchEnginePicker"].exists)
        XCTAssertTrue(app.staticTexts["DuckDuckGo"].firstMatch.exists)
        replace(app.textFields["saveCountField"], "1")
        replace(app.textFields["maximumCandidatesField"], "12")
        replace(app.textFields["pageImagesField"], "0")
        replace(app.textFields["siblingPagesField"], "0")
        let parent = root.appendingPathComponent("configured-parent-" + UUID().uuidString)
        replace(app.textFields["parentDirectoryField"], parent.path)
        app.scrollViews.firstMatch.scroll(byDeltaX: 0, deltaY: -400)
        let preview = app.checkBoxes["openSavedPreview"]
        if preview.exists && (preview.value as? String) == "1" { preview.click() }
        capture(app, "Configured search settings")
        app.buttons["完了"].click()
        let previousReports = Set(reports())
        app.buttons["startSearch"].click()
        let destination = app.textFields["searchDestination"]
        XCTAssertTrue(destination.waitForExistence(timeout: 10))
        XCTAssertEqual(URL(fileURLWithPath: try XCTUnwrap(destination.value as? String)).resolvingSymlinksInPath().path, parent.appendingPathComponent(query).resolvingSymlinksInPath().path)
        capture(app, "Default destination before cancellation")
        app.buttons["キャンセル"].click()
        XCTAssertFalse(destination.exists)
        XCTAssertEqual(Set(reports()), previousReports)
        app.buttons["startSearch"].click()
        XCTAssertTrue(destination.waitForExistence(timeout: 10))
        let selected = useDefault ? parent.appendingPathComponent(query) : root.appendingPathComponent("chosen destination-" + UUID().uuidString)
        replace(destination, selected.path)
        capture(app, "Chosen per-search destination")
        app.buttons["confirmSearchDestination"].click()
        let save = app.buttons["saveCandidate"]
        let deadline = Date().addingTimeInterval(180)
        var foundReview = false
        while Date() < deadline {
            if save.waitForExistence(timeout: 3) { foundReview = true; break }
            if app.buttons["認証後に続行"].exists {
                capture(app, "Manual authentication required")
                XCTFail("Live search requires manual authentication; no automatic challenge solving is permitted")
                return
            }
            if app.alerts.firstMatch.exists {
                capture(app, "Live search error")
                print("LIVE_SEARCH_ERROR: " + app.alerts.firstMatch.debugDescription)
                XCTFail("Live search presented an error")
                return
            }
            if app.buttons["startSearch"].isEnabled {
                capture(app, "Search ended without a review")
                let reportURLs = Set(reports()).subtracting(previousReports)
                for url in reportURLs { print("LIVE_REPORT: " + ((try? String(contentsOf: url, encoding: .utf8)) ?? "unreadable")) }
                XCTFail("Search finished without a reviewable image")
                return
            }
        }
        XCTAssertTrue(foundReview, "No real image reached review within 180 seconds")
        let canvas = app.scrollViews["reviewCanvas"]
        XCTAssertTrue(canvas.waitForExistence(timeout: 5))
        if app.scrollViews["reviewDetails"].exists { app.buttons["toggleReviewDetails"].click() }
        let compact = canvas.frame
        XCTAssertGreaterThan(compact.height, app.windows["main"].frame.height * 0.55)
        app.buttons["toggleReviewDetails"].click()
        XCTAssertLessThan(canvas.frame.height, compact.height - 40)
        app.buttons["toggleReviewDetails"].click()
        app.buttons["toggleSidebar"].click()
        XCTAssertGreaterThan(canvas.frame.width, compact.width + 200)
        capture(app, "Expanded image review without sidebar")
        app.buttons["toggleSidebar"].click()
        capture(app, "Real downloaded image before save")
        save.click()
        let finished = XCTNSPredicateExpectation(predicate: NSPredicate(format: "enabled == true"), object: app.buttons["startSearch"])
        XCTAssertEqual(XCTWaiter.wait(for: [finished], timeout: 40), .completed)
        capture(app, "Saved image and finished run")
        let newReports = Set(reports()).subtracting(previousReports)
        XCTAssertEqual(newReports.count, 1)
        let reportURL = try XCTUnwrap(newReports.first)
        let report = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: reportURL)) as? [String: Any])
        XCTAssertEqual(report["complete"] as? Bool, true)
        XCTAssertEqual(report["saved_count"] as? Int, 1)
        let output = URL(fileURLWithPath: try XCTUnwrap(report["output"] as? String))
        XCTAssertEqual(output.deletingLastPathComponent().path, selected.path)
        XCTAssertTrue(output.lastPathComponent.hasPrefix("collected_"))
        let results = try XCTUnwrap(report["results"] as? [[String: Any]])
        let saved = try XCTUnwrap(results.first { $0["status"] as? String == "saved" })
        let file = URL(fileURLWithPath: try XCTUnwrap(saved["path"] as? String))
        let data = try Data(contentsOf: file)
        XCTAssertEqual(SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined(), saved["sha256"] as? String)
        let image = try XCTUnwrap(CGImageSourceCreateWithData(data as CFData, nil))
        let dimensions = try XCTUnwrap(CGImageSourceCopyPropertiesAtIndex(image, 0, nil) as? [CFString: Any])
        XCTAssertGreaterThanOrEqual(dimensions[kCGImagePropertyPixelWidth] as? Int ?? 0, 500)
        XCTAssertGreaterThanOrEqual(dimensions[kCGImagePropertyPixelHeight] as? Int ?? 0, 500)
        print("LIVE_SAVED: " + file.path)
        app.terminate()
        app.launch()
        XCTAssertTrue(app.textFields["queryField"].waitForExistence(timeout: 15))
        XCTAssertEqual(app.textFields["queryField"].value as? String, "")
        XCTAssertFalse(app.buttons["startSearch"].isEnabled)
        replace(app.textFields["queryField"], query)
        app.buttons["startSearch"].click()
        XCTAssertTrue(destination.waitForExistence(timeout: 10))
        XCTAssertEqual(URL(fileURLWithPath: try XCTUnwrap(destination.value as? String)).resolvingSymlinksInPath().path, parent.appendingPathComponent(query).resolvingSymlinksInPath().path)
        capture(app, "Destination reset and parent retained after restart")
        app.buttons["キャンセル"].click()
    }
}
