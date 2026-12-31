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

    var key: String { "\(sha256)/\(first ?? 0)-\(last ?? 0)" }

    private var all: [PDFPosition] {
        var head = self
        head.others = nil
        return [head] + (others ?? [])
    }

    public func merged(with next: PDFPosition) -> PDFPosition {
        var newest = [String: PDFPosition]()
        for p in all + next.all where newest[p.key] == nil || newest[p.key]!.at < p.at { newest[p.key] = p }
        var sorted = newest.values.sorted { ($0.at, $0.key) > ($1.at, $1.key) }
        var head = sorted.removeFirst()
        head.others = sorted.isEmpty ? nil : sorted
        return head
    }

    public func match(_ hash: String, first: Int? = nil, last: Int? = nil) -> PDFPosition? {
        let rows = all.filter { $0.sha256 == hash }
        let result = rows.first { $0.first == first && $0.last == last } ?? rows.first { $0.first == nil }
        guard let result, result.page >= (first ?? 1), result.page <= (last ?? Int.max) else { return nil }
        return result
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
    public var note = ""
    public var tags: [String]?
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
        guard note != text else { return }
        guard version == expected, note == original else { throw LibraryError.conflict }
        guard text.utf16.count <= 64000 else { throw LibraryError.oversized }
        note = text
        modified = stamp
        version += 1
    }

    public mutating func setTag(_ tag: String, included: Bool, at stamp: Int) throws {
        let label = tag.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !label.isEmpty, label.utf16.count <= 64 else { throw LibraryError.oversized }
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

    /// Three-way merge at field granularity. Keep a competing note for review.
    func merge(base: Self?, remote: Self) -> (value: Self, conflict: Bool) {
        var result = remote
        var conflict = false
        if saved != (base?.saved ?? 0) { result.saved = saved }
        if read != (base?.read ?? false) { result.read = read }
        if note != (base?.note ?? "") && note != remote.note {
            if (base?.note ?? "") != remote.note { conflict = true }
            else {
                result.note = note
                result.version = max(version, remote.version + 1)
                result.modified = modified
            }
        }
        let before = Set(base?.tags ?? []), local = Set(tags ?? [])
        if before != local {
            var labels = (remote.tags ?? []).filter { !before.contains($0) || local.contains($0) }
            for label in tags ?? [] where !before.contains(label) && !labels.contains(label) { labels.append(label) }
            result.tags = labels.isEmpty ? nil : labels
        }
        if opened != (base?.opened ?? 0) && (opened == 0 || opened > remote.opened) {
            result.opened = opened
            result.searchId = searchId
            if opened == 0 {
                result.position = nil
                result.pdfPosition = nil
            }
        }
        if result.opened > 0 {
            if let position, position != base?.position, position.at > (remote.position?.at ?? 0) {
                result.position = position
            }
            if let pdfPosition, pdfPosition != base?.pdfPosition {
                result.pdfPosition = remote.pdfPosition?.merged(with: pdfPosition) ?? pdfPosition
            }
        }
        return (result, conflict)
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
