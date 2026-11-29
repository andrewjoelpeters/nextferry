import XCTest

final class Flow: XCTestCase {
    let safari = XCUIApplication(bundleIdentifier: "com.apple.mobilesafari")
    let spring = XCUIApplication(bundleIdentifier: "com.apple.springboard")
    let web = XCUIApplication(bundleIdentifier: "com.apple.webapp")

    func capture(_ name: String) {
        let a = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        a.name = name; a.lifetime = .keepAlways; add(a)
    }
    func label(_ app: XCUIApplication, _ text: String) -> XCUIElement {
        app.descendants(matching: .any).matching(NSPredicate(format: "label ==[c] %@", text)).firstMatch
    }
    func note(_ app: XCUIApplication, _ name: String) {
        capture(name)
        let a = XCTAttachment(string: app.debugDescription); a.name = name + "-accessibility"; a.lifetime = .keepAlways; add(a)
    }
    func testArrival() throws {
        continueAfterFailure = false
        safari.activate()
        if label(safari,"Continue").waitForExistence(timeout:3) { label(safari,"Continue").tap() }
        if label(safari,"Not Now").exists { label(safari,"Not Now").tap() }
        sleep(2)
        note(safari,"01-safari")
        if !label(safari,"When's the Next Ferry?").exists && !safari.webViews.firstMatch.exists {
            let field=safari.textFields.firstMatch
            if field.exists { field.tap(); field.typeText("https://localhost:8443/\n");sleep(3) }
        }
        let share = safari.buttons["ShareButton"].exists ? safari.buttons["ShareButton"] : safari.buttons["Share"]
        XCTAssertTrue(share.waitForExistence(timeout:8)); share.tap()
        sleep(2)
        var addHome = label(safari,"Add to Home Screen")
        if !addHome.isHittable { safari.swipeUp() }
        if !addHome.isHittable { safari.swipeUp() }
        note(safari,"02-share")
        XCTAssertTrue(addHome.isHittable); addHome.tap()
        sleep(1)
        capture("03-install")
        safari.buttons["Add"].tap()
        XCUIDevice.shared.press(.home)
        let icon = spring.icons.matching(NSPredicate(format:"label CONTAINS[c] 'Ferry'")).firstMatch
        for _ in 0..<3 where !icon.isHittable { spring.swipeLeft() }
        note(spring,"04-home")
        XCTAssertTrue(icon.isHittable); icon.tap()
        sleep(4)
        note(web,"05-installed")
        let board = web.descendants(matching:.any).matching(NSPredicate(format:"label CONTAINS[c] 'Arrives Bainbridge'")).firstMatch
        XCTAssertTrue(board.waitForExistence(timeout:15)); board.tap()
        label(web,"Set arrival alert").tap()
        capture("06-picker")
        label(web,"Set alert").tap()
        let allow = label(spring,"Allow")
        if allow.waitForExistence(timeout:8) { capture("07-permission");allow.tap() }
        let saved = label(web,"Edit arrival alert")
        if !saved.waitForExistence(timeout:3) {
            let error = label(web,"User denied push permission")
            if error.exists { note(web,"08-subscription-error") }
            web.terminate()
            XCUIDevice.shared.press(.home)
            for _ in 0..<3 where !icon.isHittable { spring.swipeLeft() }
            if icon.isHittable {
                icon.tap()
                sleep(3)
                if !label(web,"Set arrival alert").isHittable && board.isHittable { board.tap() }
                if label(web,"Set arrival alert").isHittable { label(web,"Set arrival alert").tap() }
                if label(web,"Set alert").isHittable { label(web,"Set alert").tap() }
                if allow.waitForExistence(timeout:2) { allow.tap() }
            }
        }
        let ready = saved.waitForExistence(timeout:4)
        note(web,"08-registration-retry")
        web.terminate()
        XCTAssertEqual(web.state,.notRunning)
        let finished=expectation(description:"Collector dispatch")
        URLSession.shared.dataTask(with:URL(string:"https://localhost:8443/_dispatch")!){_,resp,error in
            XCTAssertNil(error); XCTAssertEqual((resp as? HTTPURLResponse)?.statusCode,200);finished.fulfill()
        }.resume()
        wait(for:[finished],timeout:20)
        let received = spring.descendants(matching:.any).matching(NSPredicate(format:"label CONTAINS[c] 'Walla Walla approaching'")).firstMatch
        if !received.waitForExistence(timeout:8) {
            spring.coordinate(withNormalizedOffset:CGVector(dx:0.45,dy:0.001)).press(forDuration:0.1,thenDragTo:spring.coordinate(withNormalizedOffset:CGVector(dx:0.45,dy:0.85)))
        }
        note(spring,"09-delivery")
        XCTAssertTrue(ready, "WebKit did not create the subscription")
        XCTAssertTrue(received.waitForExistence(timeout:10))
    }
}
