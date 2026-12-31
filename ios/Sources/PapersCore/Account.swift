import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public struct Account: Codable, Sendable, Equatable {
    public struct Preferences: Codable, Sendable, Equatable {
        public let retain, mono, bilingual: Bool?
        public let pages: PageSelection?

        public func pageSelection(maximum: Int) -> PageSelection {
            let limit = max(1, maximum)
            switch pages {
            case .all: return .all
            case .pages(let first, let last): return .pages(min(first, limit), min(last, limit))
            case nil: return .pages(1, min(2, limit))
            }
        }

        public var outputs: (mono: Bool, bilingual: Bool) {
            (mono == true || bilingual != true, bilingual == true)
        }
    }
    public let id, email, name: String
    public let preferences: Preferences
    public let preference_revision: Int

    public struct RetentionChange: Encodable, Sendable {
        public let retain, base: Bool
        public let revision: Int
    }

    public func changingRetention(to enabled: Bool) -> RetentionChange {
        RetentionChange(retain: enabled, base: preferences.retain ?? false, revision: preference_revision)
    }
}

/// An absolute, non-sliding lifetime for the two Web credentials. Encoded only
/// into the device keychain. Never shared with file or publisher sessions.
public struct SessionCookies: Codable, Sendable {
    private struct Record: Codable, Sendable {
        let name, value: String
        let expires: Date
    }

    private static let names = ["__Host-acp-session", "__Host-acp-refresh"]
    public static let origin = URL(string: "https://" + SearchLink.host)!
    private let records: [Record]

    // Cookie-store lookups alone do not consistently filter by URL scheme.
    public static func allows(_ url: URL) -> Bool {
        url.scheme == "https" && url.host == SearchLink.host && url.port == nil &&
            url.user == nil && url.password == nil && url.fragment == nil &&
            (url.path == "/api/account" || url.path == "/api/translation")
    }

    public init?(_ jar: [HTTPCookie], previous: Self? = nil, now: Date = .now) {
        var accepted = [Record]()
        for cookie in jar {
            guard Self.names.contains(cookie.name), cookie.isSecure, cookie.path == "/",
                  cookie.domain == SearchLink.host, !cookie.value.isEmpty,
                  !accepted.contains(where: { $0.name == cookie.name }) else { continue }
            let original = previous?.records.first { $0.name == cookie.name && $0.value == cookie.value }
            guard cookie.isHTTPOnly || original != nil else { continue }
            let until: Date
            // Foundation may return only Max-Age for the server's cookies.
            // A session refresh must not reset the older refresh token's clock.
            if let age = cookie.properties?[.maximumAge] {
                guard let seconds = Int(String(describing: age)), seconds > 0 else { continue }
                until = now.addingTimeInterval(TimeInterval(min(seconds, 30 * 86400)))
            } else if let absolute = cookie.expiresDate {
                until = absolute
            } else { continue }
            let expiry = min(until, original?.expires ?? .distantFuture, now.addingTimeInterval(30 * 86400))
            guard expiry > now else { continue }
            accepted.append(Record(name: cookie.name, value: cookie.value, expires: expiry))
        }
        guard accepted.contains(where: { $0.name == "__Host-acp-refresh" }) else { return nil }
        records = accepted
    }

    public func restored(now: Date = .now) -> [HTTPCookie] {
        records.compactMap { record in
            guard Self.names.contains(record.name), record.expires > now else { return nil }
            return HTTPCookie(properties: [
                .name: record.name, .value: record.value, .originURL: Self.origin,
                .path: "/", .secure: "TRUE", .expires: record.expires
            ])
        }
    }

    public func isExpired(_ cookie: HTTPCookie, now: Date = .now) -> Bool {
        records.contains { $0.name == cookie.name && $0.value == cookie.value && $0.expires <= now }
    }
}
