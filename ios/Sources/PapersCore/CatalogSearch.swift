import Foundation
import Observation

/// The text editor and the result list share one owner. An edit invalidates
/// the previous page synchronously, including any in-flight pagination.
@MainActor @Observable
public final class CatalogSearch {
    public private(set) var query: Query
    public private(set) var input: Query.Input?
    public private(set) var page: SearchPage?
    public private(set) var rows = [Paper]()
    public private(set) var evidence = [String: SearchEvidence]()
    public private(set) var failure: String?
    public private(set) var nextFailure: String?
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private(set) var load: Task<Void, Never>?
    @ObservationIgnored private var submitted: (@MainActor (Query) -> Void)?

    public init(_ query: Query = Query()) {
        self.query = query
    }

    public func replace(_ query: Query, input: Query.Input? = nil, in catalog: Catalog) {
        guard query != self.query || input != self.input else { return }
        pause()
        self.query = query
        self.input = input
        page = nil
        rows.removeAll()
        evidence.removeAll()
        failure = nil
        nextFailure = nil
        resume(in: catalog)
    }

    public func pause() {
        generation += 1
        submitted = nil
        load?.cancel()
        load = nil
    }

    public func resume(in catalog: Catalog) {
        guard load == nil, query != Query(), page == nil else { return }
        failure = nil
        load = Task { [weak self, query, input, generation] in
            do {
                if !query.q.isEmpty { try await Task.sleep(for: .milliseconds(240)) }
                let started = ContinuousClock.now
                let result = try await catalog.search(query, limit: SearchPage.firstBatch,
                                                      explaining: true, input: input)
                guard let self, generation == self.generation else { return }
                self.evidence = result.evidence
                self.rows = result.items
                self.page = result
                self.load = nil
                let remember = self.submitted
                self.submitted = nil
                remember?(result.query)
                LocalTiming.report("First results", since: started)
            } catch {
                guard let self, generation == self.generation else { return }
                self.submitted = nil
                self.failure = error.localizedDescription
                self.load = nil
            }
        }
    }

    /// A submission during debounce waits for that exact edit, even if the
    /// user later types the same text again or switches back to literal input.
    public func submit(_ remember: @escaping @MainActor (Query) -> Void) {
        if let page { remember(page.query) }
        else if load != nil { submitted = remember }
    }

    public func retryNextPage() { nextFailure = nil }

    public func nextPage(in catalog: Catalog) async {
        guard let page, rows.count < page.total else { return }
        let ticket = generation, offset = rows.count
        do {
            let next = try await catalog.search(page.query, offset: offset, limit: SearchPage.nextBatch,
                                                explaining: true)
            guard !Task.isCancelled, ticket == generation, offset == rows.count else { return }
            guard !next.items.isEmpty else { throw CatalogError.integrity }
            evidence.merge(next.evidence) { _, fresh in fresh }
            rows.append(contentsOf: next.items)
        } catch {
            if !Task.isCancelled, ticket == generation, offset == rows.count { nextFailure = error.localizedDescription }
        }
    }
}
