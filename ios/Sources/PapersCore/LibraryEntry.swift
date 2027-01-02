import Foundation

public struct PDFPoint: Codable, Equatable, Sendable {
    public let x, y: Double
    public init(x: Double, y: Double) {
        self.x = min(1, max(0, x))
        self.y = min(1, max(0, y))
    }
}

public struct PDFPosition: Codable, Equatable, Sendable {
    public struct Copy: Codable, Equatable, Sendable {
        public let id, kind: String
        public let point: PDFPoint?
        public init(id: String, kind: String, point: PDFPoint?) {
            self.id = id
            self.kind = kind
            self.point = point
        }
    }
    public let sha256: String
    public let page, at: Int
    public let first, last: Int?
    public let copy: Copy?
    public private(set) var others: [PDFPosition]?

    public init(sha256: String, page: Int, at: Int, first: Int? = nil, last: Int? = nil, copy: Copy? = nil) {
        self.sha256 = sha256
        self.page = page
        self.at = at
        self.first = first
        self.last = last
        self.copy = copy
    }

    static func key(_ hash: String, first: Int?, last: Int?) -> String {
        "\(hash)/\(first ?? 0)-\(last ?? 0)"
    }

    var key: String { Self.key(sha256, first: first, last: last) }

    private var single: PDFPosition {
        var head = self
        head.others = nil
        return head
    }

    private var all: [PDFPosition] { [single] + (others ?? []) }
    var scopes: Set<String> { Set(all.map(\.key)) }

    public func merged(with next: PDFPosition) -> PDFPosition {
        var newest = [String: PDFPosition]()
        for p in all + next.all where newest[p.key] == nil || newest[p.key]!.at < p.at { newest[p.key] = p }
        var sorted = newest.values.sorted { ($0.at, $0.key) > ($1.at, $1.key) }
        var head = sorted.removeFirst()
        head.others = sorted.isEmpty ? nil : sorted
        return head
    }

    func exact(_ hash: String, first: Int?, last: Int?) -> PDFPosition? {
        if sha256 == hash && self.first == first && self.last == last { return single }
        return others?.first { $0.sha256 == hash && $0.first == first && $0.last == last }
    }

    public func match(_ hash: String, first: Int? = nil, last: Int? = nil) -> PDFPosition? {
        let result = exact(hash, first: first, last: last) ?? (first == nil ? nil : exact(hash, first: nil, last: nil))
        guard let result, result.page >= (first ?? 1), result.page <= (last ?? Int.max) else { return nil }
        return result
    }
}

/// A selection or an edit may change the spelling of a symbol without changing
/// Swift's canonical string equality. Notes and tags have the same identity as
/// on the Web and in the shared core. Both stay plain strings on the wire.
@propertyWrapper
public struct LibraryText: Codable, Hashable, Comparable, ExpressibleByStringLiteral, Sendable {
    public var text: String
    public var wrappedValue: String {
        get { text }
        set { text = newValue }
    }
    public init(_ text: String = "") { self.text = text }
    public init(stringLiteral value: String) { text = value }
    public init(from decoder: Decoder) throws { text = try String(from: decoder) }
    public func encode(to encoder: Encoder) throws { try text.encode(to: encoder) }

    public static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.text.utf8.elementsEqual(rhs.text.utf8)
    }

    public static func < (lhs: Self, rhs: Self) -> Bool {
        // Preserve existing bookmark digest order, breaking ties by source.
        if lhs.text != rhs.text { return lhs.text < rhs.text }
        return lhs.text.utf8.lexicographicallyPrecedes(rhs.text.utf8)
    }
}

public struct LibraryEntry: Codable, Equatable, Sendable, Identifiable {
    public struct Position: Codable, Equatable, Sendable {
        public let snapshot, section: String
        public let ratio: Double
        public let at: Int
        public init(snapshot: String, section: String, ratio: Double, at: Int) {
            self.snapshot = snapshot
            self.section = section
            self.ratio = ratio
            self.at = at
        }
    }

    public var id: String { card.id }
    public var card: Paper
    public var snapshot: String
    public var saved = 0, opened = 0, modified = 0, version = 0
    public var read = false
    @LibraryText public var note: String
    public var tags: [LibraryText]?
    public var searchId: String?
    public var position: Position?
    public var pdfPosition: PDFPosition?

    public init(card: Paper, snapshot: String) {
        self.card = card.libraryCard
        self.snapshot = snapshot
    }

    /// An editor may be open across a sync or deletion. Compare both the text
    /// it actually displayed and its version before replacing an existing note.
    public mutating func updateNote(_ text: String, replacing original: String, version expected: Int, at stamp: Int) throws {
        guard _note != LibraryText(text) else { return }
        guard version == expected, _note == LibraryText(original) else { throw LibraryError.conflict }
        guard text.utf16.count <= 64000 else { throw LibraryError.oversized }
        note = text
        modified = stamp
        version += 1
    }

    public mutating func setTag(_ tag: String, included: Bool, at stamp: Int) throws {
        let label = LibraryText(tag.trimmingCharacters(in: .whitespacesAndNewlines))
        guard !label.text.isEmpty, label.text.utf16.count <= 64 else { throw LibraryError.oversized }
        var current = tags ?? []
        if included {
            guard !current.contains(label) else { return }
            current.append(label)
            if saved == 0 { saved = stamp }
        } else {
            current.removeAll { $0 == label }
        }
        tags = current.isEmpty ? nil : current
    }

    /// Preserve the frontend's explicit nulls, and never duplicate the paper body in a sync record.
    private struct Card: Encodable {
        let paper: Paper
        enum Keys: CodingKey { case id, title, venue, year, authors, track, topic, presentation, status }
        func encode(to encoder: Encoder) throws {
            var c = encoder.container(keyedBy: Keys.self)
            try c.encode(paper.id, forKey: .id)
            try c.encode(paper.title, forKey: .title)
            try c.encode(paper.venue, forKey: .venue)
            try c.encode(paper.year, forKey: .year)
            try c.encode(paper.authors, forKey: .authors)
            try c.encode(paper.track, forKey: .track)
            try c.encode(paper.topic, forKey: .topic)
            try c.encode(paper.presentation, forKey: .presentation)
            try c.encode(paper.status, forKey: .status)
        }
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(Card(paper: card), forKey: .card)
        try c.encode(snapshot, forKey: .snapshot)
        try c.encode(saved, forKey: .saved)
        try c.encode(opened, forKey: .opened)
        try c.encode(modified, forKey: .modified)
        try c.encode(version, forKey: .version)
        try c.encode(read, forKey: .read)
        try c.encode(note, forKey: .note)
        try c.encodeIfPresent(tags, forKey: .tags)
        try c.encodeIfPresent(searchId, forKey: .searchId)
        try c.encodeIfPresent(position, forKey: .position)
        try c.encodeIfPresent(pdfPosition, forKey: .pdfPosition)
    }
}

public struct SavedSearch: Codable, Sendable, Equatable, Identifiable {
    public let id, snapshot: String
    public var query: Query
    public var at: Int
    public var pinned: Bool

    public init(id: String, snapshot: String, query: Query, at: Int, pinned: Bool) {
        self.id = id
        self.snapshot = snapshot
        self.query = query
        self.at = at
        self.pinned = pinned
    }
}

public struct Translation: Codable, Sendable, Equatable, Identifiable {
    public struct Signal: Codable, Sendable, Equatable {
        public let code: String
        public let fields: [String]
        public init(code: String, fields: [String]) { self.code = code; self.fields = fields }
    }
    public let key, paperId, sourceHash, title, abstract, model, target: String
    public let created: Int
    public let signals: [Signal]
    public let retainedOnly: Bool
    public var id: String { key }

    public init(key: String, paperId: String, sourceHash: String, title: String, abstract: String, model: String,
                created: Int, signals: [Signal], retainedOnly: Bool) {
        self.key = key
        self.paperId = paperId
        self.sourceHash = sourceHash
        self.title = title
        self.abstract = abstract
        self.model = model
        self.created = created
        self.signals = signals
        self.retainedOnly = retainedOnly
        self.target = "zh-CN"
    }
}
