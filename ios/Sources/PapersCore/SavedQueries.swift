import Foundation

public extension Query {
    func libraryQuery() throws -> Self {
        do { return try normalized() }
        catch { throw LibraryError.invalid }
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
