import Foundation
import Security
import Synchronization
import PapersCore

enum CloudError: LocalizedError {
    case service(String), credentials, malformed, invalidFile, unresolved
    var needsLogin: Bool {
        if case .service(let code) = self { return ["CLOUD_SIGN_IN", "ACCOUNT_CHANGED"].contains(code) }
        return false
    }
    var errorDescription: String? {
        switch self {
        case .credentials: return "无法访问此设备的钥匙串。请解锁设备后重试。"
        case .malformed: return "云端响应与当前版本不匹配。"
        case .invalidFile: return "文件与服务器记录不符，已停止打开。"
        case .unresolved: return "尚未确认服务器是否受理。请先在翻译中查回执，避免重复计费。"
        case .service(let code):
            return switch code {
            case "CLOUD_SIGN_IN", "ACCOUNT_CHANGED": "登录已失效，本机修改已保留。请重新登录原账号。"
            case "SYNC_RESET": "云端书库版本早于本机。已保留本机资料，请先导出备份，核对云端版本后再同步。"
            case "OTP_RATE_LIMIT": "验证码请求过于频繁，请稍后再试。"
            case "INVALID_CODE": "验证码无效或已过期。"
            case "INVALID_EMAIL": "请检查邮箱地址。"
            case "MODEL_CHANGED": "模型已在其他设备上更新，请刷新后重试。"
            case "MODEL_IN_USE": "此模型还有进行中的任务。"
            case "PROVIDER_KEY_REQUIRED": "需要此模型的 API 密钥。"
            case "EGRESS_DENIED": "请填写兼容服务的 HTTPS 基础地址。"
            case "PREFERENCES_CHANGED": "其他设备刚更新了偏好，请刷新后重试。"
            case "NOT_FOUND": "找不到此记录，可能已删除或已过期。"
            default: Self.translationFailure(code) ?? "请求未完成（\(code)）。"
            }
        }
    }
}

private struct LoginState: Codable {
    let account: Account
    let cookies: SessionCookies

    // An in-flight response from the old account cannot overwrite a new login.
    private static let writer = Mutex<UUID?>(nil)

    private static var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "io.github.violet2726.papers.session",
         kSecAttrAccount as String: "current"]
    }
    static func load(for session: UUID) throws -> LoginState? {
        try writer.withLock { current in
            let saved = try read()
            current = saved == nil ? nil : session
            return saved
        }
    }
    private static func read() throws -> LoginState? {
        var request = query
        request[kSecReturnData as String] = true
        var result: CFTypeRef?
        let status = SecItemCopyMatching(request as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = result as? Data else { throw CloudError.credentials }
        return try JSONDecoder().decode(Self.self, from: data)
    }
    func save(for session: UUID, activating: Bool) throws {
        try Self.writer.withLock { current in
            guard activating || session == current else { throw LibraryError.wrongAccount }
            try write()
            current = session
        }
    }
    private func write() throws {
        let attributes: [String: Any] = [
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
            kSecValueData as String: try JSONEncoder().encode(self)
        ]
        let status = SecItemUpdate(Self.query as CFDictionary, attributes as CFDictionary)
        if status == errSecItemNotFound {
            let insert = Self.query.merging(attributes) { _, new in new }
            guard SecItemAdd(insert as CFDictionary, nil) == errSecSuccess else { throw CloudError.credentials }
        } else if status != errSecSuccess { throw CloudError.credentials }
    }
    static func clear(for session: UUID) throws {
        try writer.withLock { current in
            guard current == session else { throw LibraryError.wrongAccount }
            let status = SecItemDelete(query as CFDictionary)
            if status != errSecSuccess && status != errSecItemNotFound { throw CloudError.credentials }
            current = nil
        }
    }
}

final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

struct EmptyReply: Decodable, Sendable {}

/// This ephemeral session is bound to exactly one login. It is never used for publisher or Blob URLs.
actor Cloud {
    enum API: String { case account, translation }
    private static let origin = SessionCookies.origin
    private let id = UUID()
    private var saved: SessionCookies?
    private var account: Account?
    private let session: URLSession
    private let jar: HTTPCookieStorage
    private var closed = false

    init() {
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.urlCredentialStorage = nil
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.timeoutIntervalForRequest = 40
        config.timeoutIntervalForResource = 180
        config.httpCookieAcceptPolicy = .onlyFromMainDocumentDomain
        jar = config.httpCookieStorage!
        session = URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
    }

    deinit { session.invalidateAndCancel() }

    func restore() throws -> Account? {
        guard !closed, account == nil else { throw LibraryError.wrongAccount }
        guard let state = try LoginState.load(for: id) else { return nil }
        guard UUID(uuidString: state.account.id) != nil else { throw CloudError.credentials }
        account = state.account
        saved = state.cookies
        for cookie in state.cookies.restored() { jar.setCookie(cookie) }
        return state.account
    }

    private func persist(_ user: Account, activating: Bool = false) throws {
        let jarCookies = jar.cookies(for: Self.origin) ?? []
        guard let cookies = SessionCookies(jarCookies, previous: saved) else {
            if activating { throw CloudError.credentials }
            throw CloudError.service("CLOUD_SIGN_IN")
        }
        try LoginState(account: user, cookies: cookies).save(for: id, activating: activating)
        saved = cookies
    }

    func sendCode(email: String) async throws {
        let _: EmptyReply = try await post(.account, "code", ["email": email])
    }

    func verify(email: String, code: String) async throws -> Account {
        guard account == nil else { throw LibraryError.wrongAccount }
        let user: Account = try await post(.account, "verify", ["email": email, "code": code])
        guard UUID(uuidString: user.id) != nil else { throw CloudError.malformed }
        return user
    }

    // Only switch the keychain after opening the correct local library.
    func activate(_ user: Account) throws {
        guard !closed, account == nil else { throw LibraryError.wrongAccount }
        try persist(user, activating: true)
        account = user
    }

    func update(_ user: Account) throws {
        guard !closed && account?.id == user.id else { throw LibraryError.wrongAccount }
        if let account, account.preference_revision > user.preference_revision { return }
        if user != account { try persist(user) }
        account = user
    }

    func invalidate() {
        closed = true
        session.invalidateAndCancel()
    }

    func logout() async throws {
        let _: EmptyReply? = try? await request(.account, "session", method: "DELETE")
        try LoginState.clear(for: id)
        closed = true
        session.invalidateAndCancel()
        account = nil
        saved = nil
        jar.removeCookies(since: .distantPast)
    }

    func post<Body: Encodable & Sendable, Reply: Decodable & Sendable>(
        _ api: API, _ path: String, _ value: Body, key: String? = nil
    ) async throws -> Reply {
        try await request(api, path, method: "POST", body: JSONEncoder().encode(value), key: key)
    }

    func request<Reply: Decodable & Sendable>(
        _ api: API, _ path: String, method: String = "GET", body: Data? = nil,
        key: String? = nil, params: [URLQueryItem] = []
    ) async throws -> Reply {
        let (data, _) = try await fetch(api, path, method: method, body: body, key: key, params: params)
        if data.isEmpty, let empty = EmptyReply() as? Reply { return empty }
        return try JSONDecoder().decode(Reply.self, from: data)
    }

    func fetch(_ api: API, _ path: String, method: String = "GET", body: Data? = nil,
               key: String? = nil, params: [URLQueryItem] = []) async throws -> (Data, HTTPURLResponse) {
        guard !closed, account != nil || (api == .account && ["code", "verify"].contains(path)) else {
            throw LibraryError.wrongAccount
        }
        if let saved {
            for cookie in jar.cookies ?? [] where saved.isExpired(cookie) { jar.deleteCookie(cookie) }
        }
        let url = Self.origin.appending(path: "api/" + api.rawValue)
            .appending(queryItems: [URLQueryItem(name: "path", value: path)] + params)
        guard SessionCookies.allows(url) else { throw CloudError.malformed }
        var request = URLRequest(url: url)
        request.mainDocumentURL = Self.origin
        request.httpMethod = method
        request.httpBody = body
        request.setValue("1", forHTTPHeaderField: "X-ACP-Client")
        request.setValue(account?.id, forHTTPHeaderField: "X-ACP-Account")
        request.setValue(key, forHTTPHeaderField: "Idempotency-Key")
        if body != nil { request.setValue("application/json", forHTTPHeaderField: "Content-Type") }
        let (data, response) = try await session.data(for: request)
        guard !closed, let http = response as? HTTPURLResponse, http.url == url else {
            throw CloudError.malformed
        }
        if let account, http.value(forHTTPHeaderField: "Set-Cookie") != nil, !(api == .account && path == "session" && method == "DELETE") {
            try persist(account)
        }
        guard (200...299).contains(http.statusCode) else {
            let issue = try? JSONDecoder().decode([String: String].self, from: data)
            let code = issue?["code"] ?? "HTTP_\(http.statusCode)"
            throw CloudError.service(code.range(of: "^[A-Z0-9_]{1,64}$", options: .regularExpression) == nil ? "HTTP_\(http.statusCode)" : code)
        }
        return (data, http)
    }
}
