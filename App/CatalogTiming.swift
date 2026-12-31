import Foundation
import OSLog
import PapersCore

/// Join simulator console timestamps to UI test recordings. Never log a query,
/// account, document, identifier or network response.
enum LocalTiming {
    #if targetEnvironment(simulator)
    private static let log = Logger(subsystem: "io.github.violet2726.papers", category: "timing")
    #endif

    static func report(_ event: StaticString, since start: ContinuousClock.Instant? = nil) {
        #if targetEnvironment(simulator)
        let name = String(describing: event)
        if let start {
            let elapsed = start.duration(to: .now).components
            let ms = Double(elapsed.seconds) * 1000 + Double(elapsed.attoseconds) / 1e15
            log.notice("\(name, privacy: .public) \(ms, format: .fixed(precision: 2), privacy: .public) ms")
        } else {
            log.notice("\(name, privacy: .public)")
        }
        #endif
    }
}

/// Explicit local measurement with no account, query history, telemetry or
/// thresholds derived from other devices. Exercise the same first page as SearchView.
struct CatalogTiming: Sendable {
    struct Sample: Sendable, Identifiable {
        let id: String
        let total: Int
        let elapsed: [Duration]

        var median: Duration { elapsed.dropFirst().sorted()[1] }
    }
    let samples: [Sample]
    var firstSearch: Duration { samples[0].elapsed[0] }

    private init(samples: [Sample]) { self.samples = samples }

    @concurrent
    static func measure(_ catalog: Catalog) async throws -> Self {
        let inputs = ["retrieval", "acl-2023-short.133", "title:\"graph neural networks\"",
                      "reinforcement learning", "contrastiv*", "the"]
        var totals = [Int](repeating: -1, count: inputs.count)
        var laps = [[Duration]](repeating: [], count: inputs.count)
        let clock = ContinuousClock()
        await catalog.releaseCaches()
        for _ in 0..<4 {
            for i in inputs.indices {
                try Task.checkCancellation()
                let query = Query(inputs[i])
                let start = clock.now
                let page = try await catalog.search(query, explaining: true)
                laps[i].append(start.duration(to: clock.now))
                if totals[i] == -1 { totals[i] = page.total }
                guard totals[i] == page.total, page.items.count == min(30, page.total) else { throw CatalogError.integrity }
            }
        }
        return Self(samples: inputs.indices.map { Sample(id: inputs[$0], total: totals[$0], elapsed: laps[$0]) })
    }
}
