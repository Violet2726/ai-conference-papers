import Foundation

/// The same compact JSON files as frontend/src/library/backup.ts. A file has
/// no session, API keys, private document URLs, pending mutations or receipts.
public enum LibraryBackup {
    public static let byteLimit = 48 * 1024 * 1024
    private static let recordLimit = 10_000
    private static let checksumTag = Data(#","checksum":""#.utf8)

    private struct Payload: Decodable {
        let kind, created_at: String
        let contract: Int
        let papers: [LibraryEntry]
        let queries: [SavedSearch]
        let translations: [Translation]
    }

    /// Web checksums the result of JSON.stringify. Coordinate values are the
    /// only floating point fields. Normalize small exponents without touching
    /// text embedded in notes, tags, queries or abstracts.
    private static func record(_ value: LibraryValue, encoder: JSONEncoder) throws -> Data {
        let data = try encoder.encode(value)
        guard case .paper(let entry) = value, entry.position != nil || entry.pdfPosition != nil else { return data }
        var text = String(decoding: data, as: UTF8.self)
        let numbers = #/"(?:x|y|ratio)":(-0|[0-9.]+e-[0-9]+)(?=,|\})/#
        for match in text.matches(of: numbers).reversed() {
            let captured = match.1
            var replacement = "0"
            if captured != "-0" {
                let parts = captured.split(separator: "e")
                guard parts.count == 2, let exponent = Int(parts[1]) else { throw LibraryError.invalid }
                let digits = parts[0].filter { $0 != "." }
                if exponent >= -6 {
                    replacement = "0." + String(repeating: "0", count: -exponent - 1) + digits
                } else {
                    replacement = String(parts[0]) + "e" + String(exponent)
                }
            }
            text.replaceSubrange(captured.startIndex..<captured.endIndex, with: replacement)
        }
        return Data(text.utf8)
    }

    /// Produce one part at a time so a large archive need not be held twice.
    public static func export(_ snapshot: LibrarySnapshot, created: Date = Date(), emit: (Data) throws -> Void) throws {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes]
        let stamp = created.ISO8601Format(Date.ISO8601FormatStyle(includingFractionalSeconds: true))
        let prefix = Data(#"{"kind":"library","contract":1,"created_at":"\#(stamp)","papers":["#.utf8)
        let divider = [Data(#"],"queries":["#.utf8), Data(#"],"translations":["#.utf8)]
        var body = prefix
        var count = 0, table = 0
        func advance(_ index: Int) {
            while table < index { body.append(divider[table]); table += 1 }
        }
        func finish() throws {
            advance(2)
            body.append(contentsOf: "]}".utf8)
            let hash = fingerprint(body)
            body.removeLast()
            body.append(checksumTag)
            body.append(contentsOf: hash.utf8)
            body.append(contentsOf: "\"}\n".utf8)
            guard body.count <= byteLimit else { throw LibraryError.oversized }
            try emit(body)
            count = 0
            body = prefix
            table = 0
        }
        func append(_ value: LibraryValue, to index: Int) throws {
            try Task.checkCancellation()
            let bytes = try record(value, encoder: encoder)
            if count > 0 && (count >= recordLimit || body.count + bytes.count > byteLimit - 1024) { try finish() }
            advance(index)
            if body.last != 91 { body.append(44) } // comma after an existing object
            body.append(bytes)
            count += 1
        }
        for entry in snapshot.entries.values.sorted(by: { $0.id < $1.id }) { try append(.paper(entry), to: 0) }
        for value in snapshot.queries { try append(.query(value), to: 1) }
        for value in snapshot.translations { try append(.translation(value), to: 2) }
        try finish()
    }

    public static func read(_ bytes: Data) throws -> [LibraryValue] {
        guard bytes.count <= byteLimit, bytes.count > 80 else { throw LibraryError.invalid }
        var body = bytes
        if body.last == 10 { body.removeLast() }
        guard body.suffix(2).elementsEqual("\"}".utf8) else { throw LibraryError.invalid }
        body.removeLast(2)
        let checksum = String(decoding: body.suffix(64), as: UTF8.self)
        body.removeLast(64)
        guard body.suffix(checksumTag.count) == checksumTag else { throw LibraryError.invalid }
        body.removeLast(checksumTag.count)
        body.append(125)
        guard fingerprint(body) == checksum else { throw LibraryError.invalid }
        let file = try JSONDecoder().decode(Payload.self, from: body)
        guard file.kind == "library", file.contract == 1,
              (try? Date(file.created_at, strategy: Date.ISO8601FormatStyle(includingFractionalSeconds: true))) != nil,
              file.papers.count + file.queries.count + file.translations.count <= recordLimit else {
            throw LibraryError.invalid
        }
        var keys = Set<String>()
        var records = [LibraryValue]()
        func add(_ item: LibraryValue) throws {
            try Task.checkCancellation()
            guard keys.insert(item.table + "/" + item.key).inserted else { throw LibraryError.invalid }
            try item.checked()
            guard try JSONEncoder().encode(item).count < 1_390_000 else { throw LibraryError.invalid }
            records.append(item)
        }
        for var entry in file.papers {
            entry.card = entry.card.libraryCard
            if let labels = entry.tags {
                var seen = Set<String>()
                entry.tags = labels.isEmpty ? nil : labels.filter { seen.insert($0).inserted }
            }
            try add(.paper(entry))
        }
        for var search in file.queries {
            search.query = try search.query.libraryQuery()
            guard try fingerprint(search.query.identityBytes(snapshot: search.snapshot)) == search.id else {
                throw LibraryError.invalid
            }
            try add(.query(search))
        }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes]
        for value in file.translations {
            let identity = [value.paperId, value.sourceHash, value.target, value.model]
            guard try fingerprint(encoder.encode(identity)) == value.key else { throw LibraryError.invalid }
            try add(.translation(value))
        }
        return records
    }
}
