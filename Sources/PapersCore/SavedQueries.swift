import Foundation

public extension Query {
    func libraryQuery() throws -> Self {
        var q = try normalized()
        func strings(_ values: [String]) throws -> [String] {
            guard values.count <= 128, values.allSatisfy({ !$0.isEmpty && $0.unicodeScalars.count <= 512 &&
                !$0.matches(#"[\x00-\x1f]"#) }) else { throw LibraryError.invalid }
            var result = [String]()
            for value in values.sorted(by: { $0.utf8.lexicographicallyPrecedes($1.utf8) }) {
                if result.last?.utf8.elementsEqual(value.utf8) != true { result.append(value) }
            }
            return result
        }
        guard years.count <= 128, years.allSatisfy({ (1900...2200).contains($0) }) else { throw LibraryError.invalid }
        q.editions = try strings(q.editions)
        q.venues = try strings(q.venues)
        q.years = Set(years).sorted()
        q.tracks = try strings(q.tracks)
        q.topics = try strings(q.topics)
        q.presentations = try strings(q.presentations)
        return q
    }

    /// The website hashes [snapshot, query] in emptyQuery() insertion order, including empty fields.
    func identityBytes(snapshot: String) throws -> Data {
        let value = try libraryQuery()
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes]
        func json(_ field: some Encodable) throws -> String {
            String(decoding: try encoder.encode(field), as: UTF8.self)
        }
        let fields = try [
            "\"q\":" + json(value.q), "\"editions\":" + json(value.editions),
            "\"venues\":" + json(value.venues), "\"years\":" + json(value.years),
            "\"tracks\":" + json(value.tracks), "\"topics\":" + json(value.topics),
            "\"presentations\":" + json(value.presentations), "\"author\":" + json(value.author),
            "\"sort\":" + json(value.sort), "\"expand\":" + json(value.expand),
            "\"explore\":" + json(value.explore), "\"include_inactive\":" + json(value.include_inactive),
            "\"with_abstract\":" + json(value.with_abstract)
        ]
        return try Data(("[" + json(snapshot) + ",{" + fields.joined(separator: ",") + "}]").utf8)
    }
}
