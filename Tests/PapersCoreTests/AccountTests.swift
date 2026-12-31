import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
import Testing
@testable import PapersCore

/// Use the exact flags emitted by Web's server/auth.ts and a non-credential
/// value. No application or shared cookie store is touched by these tests.
private func webCookie(_ name: String, value: String, age: Int) throws -> HTTPCookie {
    let header = name + "=" + value + "; HttpOnly; Secure; Path=/; SameSite=Lax; Max-Age=" + String(age)
    return try #require(HTTPCookie.cookies(withResponseHeaderFields: ["Set-Cookie": header],
                                          for: SessionCookies.origin).first)
}

@Test func sessionRotationNeverExtendsAnUnchangedRefreshCredential() throws {
    let now = Date()
    let session = try webCookie("__Host-acp-session", value: "fixture-a", age: 300)
    let refresh = try webCookie("__Host-acp-refresh", value: "fixture-b", age: 30 * 86400)
    let extra = try webCookie("publisher", value: "unrelated", age: 1000)
    let saved = try #require(SessionCookies([session, refresh, extra], now: now))
    let stored = try JSONEncoder().encode(saved)
    let opened = try JSONDecoder().decode(SessionCookies.self, from: stored)
    let restored = opened.restored(now: now)
    #expect(restored.count == 2)
    #expect(restored.allSatisfy { $0.isSecure && $0.path == "/" && $0.domain == SearchLink.host })
    let jar = try #require(URLSessionConfiguration.ephemeral.httpCookieStorage)
    for cookie in restored { jar.setCookie(cookie) }
    let path = SessionCookies.origin.appending(path: "api/account")
    #expect(jar.cookies(for: path)?.count == 2)
    #expect(SessionCookies.allows(path))
    #expect(SessionCookies.allows(SessionCookies.origin.appending(path: "api/translation").appending(
        queryItems: [.init(name: "path", value: "translations/items")])))
    for url in ["http://" + SearchLink.host + "/api/account", "https://other.example.org/api/account",
                "https://user@" + SearchLink.host + "/api/account", "https://" + SearchLink.host + "/papers"] {
        #expect(!SessionCookies.allows(URL(string: url)!))
    }
    #expect((jar.cookies(for: URL(string: "https://aclanthology.org/")!) ?? []).isEmpty)
    #expect(opened.restored(now: now + 360).map(\.name) == ["__Host-acp-refresh"])
    #expect(opened.isExpired(session, now: now + 360))
    let newSession = try webCookie("__Host-acp-session", value: "rotated", age: 3600)
    let next = try #require(SessionCookies([refresh, newSession], previous: saved, now: now + 360))
    #expect(next.restored(now: now + 420).count == 2)
    #expect(next.restored(now: now + 30 * 86400 + 120).isEmpty)
    #expect(SessionCookies([refresh], previous: next, now: now + 30 * 86400 + 120) == nil)
    #expect(SessionCookies([session, extra], now: now) == nil)
    #expect(SessionCookies(restored, previous: opened, now: now) != nil)
}

@Test func sharedPDFChoicesAreBoundedToTheNewSource() throws {
    let input = Data(#"{"retain":true,"bilingual":true,"mono":false,"pages":{"first":3,"last":12}}"#.utf8)
    let choices = try JSONDecoder().decode(Account.Preferences.self, from: input)
    #expect(choices.pageSelection(maximum: 9) == .pages(3, 9))
    #expect(choices.pageSelection(maximum: 1) == .pages(1, 1))
    #expect(choices.outputs.bilingual && !choices.outputs.mono)
    let fresh = try JSONDecoder().decode(Account.Preferences.self, from: Data("{}".utf8))
    #expect(fresh.pageSelection(maximum: 80) == .pages(1, 2))
    #expect(!fresh.outputs.bilingual && fresh.outputs.mono)
    let full = try JSONDecoder().decode(Account.Preferences.self, from: Data(#"{"pages":"all","mono":true}"#.utf8))
    #expect(full.pageSelection(maximum: 20) == .all)
}
