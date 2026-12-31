import Foundation
import Synchronization
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Only the public SDK distribution is addressed. No account cookies, query
/// strings, personal identifiers or authorization headers travel with a block.
struct CatalogTransport: Sendable {
    typealias Send = @Sendable (String, Int, Bool, Range<Int>?) async throws -> Data
    let site: Bool
    let send: Send

    func read(_ path: String, _ limit: Int, _ cellular: Bool) async throws -> Data {
        try await send(path, limit, cellular, nil)
    }

    static let web = website(URL(string: "https://" + SearchLink.host + "/")!)

    // Keep the public, credential-free connection pool alive across catalog
    // replacements. One receiver belongs to exactly one session, so URLSession
    // task identifiers are unique even when downloads overlap an update.
    private static let receiver = Receiver()
    private static let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpMaximumConnectionsPerHost = 6
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.timeoutIntervalForRequest = 30
        configuration.timeoutIntervalForResource = 90
        return URLSession(configuration: configuration, delegate: receiver, delegateQueue: nil)
    }()

    static func website(_ origin: URL) -> Self {
        Self(site: true) { path, limit, cellular, range in
            let url = origin.appending(path: path)
            var request = URLRequest(url: url)
            request.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
            if let range {
                guard range.lowerBound >= 0, !range.isEmpty, range.upperBound <= limit else { throw CatalogError.integrity }
                request.setValue("bytes=\(range.lowerBound)-\(range.upperBound - 1)", forHTTPHeaderField: "Range")
            }
            request.allowsCellularAccess = cellular
            #if os(iOS)
            request.allowsExpensiveNetworkAccess = cellular
            request.allowsConstrainedNetworkAccess = cellular
            #endif
            return try await receiver.read(session.dataTask(with: request), limit: limit, range: range)
        }
    }
}

/// Bound the response as bytes arrive, including when there is no Content-Length.
/// A single ephemeral session can multiplex all the small immutable objects.
private final class Receiver: NSObject, URLSessionDataDelegate {
    struct Request {
        let limit: Int
        let range: Range<Int>?
        let result: CheckedContinuation<Data, Error>
        var data = Data()
    }
    private let active = Mutex([Int: Request]())

    func read(_ task: URLSessionDataTask, limit: Int, range: Range<Int>?) async throws -> Data {
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { result in
                active.withLock { $0[task.taskIdentifier] = Request(limit: limit, range: range, result: result) }
                if Task.isCancelled { task.cancel() }
                task.resume()
            }
        } onCancel: {
            // Cancelling an unregistered URLSession task can deliver the
            // completion before its continuation exists. Registration checks
            // Task.isCancelled again after inserting the request.
            if self.active.withLock({ $0[task.taskIdentifier] != nil }) { task.cancel() }
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        let id = dataTask.taskIdentifier
        let exceeded: Request? = active.withLock { tasks in
            guard let max = tasks[id]?.limit else { return nil }
            guard dataTask.countOfBytesExpectedToReceive <= max, (tasks[id]?.data.count ?? 0) + data.count <= max
            else { return tasks.removeValue(forKey: id) }
            tasks[id]?.data.append(data)
            return nil
        }
        if let exceeded {
            dataTask.cancel()
            exceeded.result.resume(throwing: CatalogError.integrity)
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let request = active.withLock({ $0.removeValue(forKey: task.taskIdentifier) }) else { return }
        let result = request.result
        if let error {
            switch (error as? URLError)?.code {
            case .notConnectedToInternet, .dataNotAllowed, .internationalRoamingOff:
                result.resume(throwing: CatalogDeliveryError.offline)
            case .cancelled: result.resume(throwing: CancellationError())
            default: result.resume(throwing: CatalogDeliveryError.unavailable)
            }
        } else if let http = task.response as? HTTPURLResponse, http.url == task.originalRequest?.url {
            switch http.statusCode {
            case 200:
                if let range = request.range {
                    guard request.data.count == request.limit else {
                        result.resume(throwing: CatalogError.integrity)
                        return
                    }
                    result.resume(returning: request.data.subdata(in: range))
                } else { result.resume(returning: request.data) }
            case 206:
                guard let range = request.range, request.data.count == range.count,
                      http.value(forHTTPHeaderField: "Content-Range") ==
                        "bytes \(range.lowerBound)-\(range.upperBound - 1)/\(request.limit)" else {
                    result.resume(throwing: CatalogError.integrity)
                    return
                }
                result.resume(returning: request.data)
            case 404, 410: result.resume(throwing: CatalogDeliveryError.outdated)
            default: result.resume(throwing: CatalogDeliveryError.unavailable)
            }
        } else { result.resume(throwing: CatalogError.integrity) }
    }
}
