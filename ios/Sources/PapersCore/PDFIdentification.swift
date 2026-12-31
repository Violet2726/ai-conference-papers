import Foundation

public struct PaperSuggestion: Sendable, Equatable {
    public let paper: Paper
    public let printed: Bool
}

extension Catalog {
    /// Neither the filename nor the current association is evidence.
    /// Only the shared reader compares the complete printed title against
    /// catalog records. A match is a suggestion, never proof of provenance.
    public func suggestedPapers(metadata: String?, lines: [ReadingLandmark.Line],
                                editions: [String] = []) async throws -> [PaperSuggestion] {
        struct Candidate: Decodable {
            let ordinal: Int
            let printed: Bool
        }
        try await beginRead()
        defer { endRead() }
        let title = metadata.flatMap { $0.utf8.count <= 2048 ? $0 : nil }
        let matches: [Candidate] = try await request(.init(op: "suggest", text: title, editions: editions),
                                                      body: JSONEncoder().encode(lines))
        let papers = try await records(matches.map(\.ordinal), detail: false)
        return zip(papers, matches).map { PaperSuggestion(paper: $0, printed: $1.printed) }
    }
}
