import Foundation
#if targetEnvironment(simulator)
import OSLog
#endif

/// Join simulator console timestamps to UI test recordings. Never log a query,
/// account, document, identifier or network response.
public enum LocalTiming {
    #if targetEnvironment(simulator)
    private static let log = Logger(subsystem: "io.github.violet2726.papers", category: "timing")
    #endif

    public static func report(_ event: StaticString, since start: ContinuousClock.Instant? = nil) {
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
