import Foundation

public enum PDFKind: String, Codable, Sendable, CaseIterable {
    case original, monolingual, bilingual
    public var label: String {
        switch self {
        case .original: "原文"
        case .monolingual: "译文"
        case .bilingual: "双语对照"
        }
    }
}

public struct PDFFile: Codable, Identifiable, Hashable, Sendable {
    public struct Origin: Codable, Hashable, Sendable {
        public let title: String
        public var paper: String?
        public var kind: PDFKind = .original
        public var task: String?
        public var hash: String?
        public var first: Int?
        public var last: Int?

        public init(title: String, paper: String? = nil, kind: PDFKind = .original, task: String? = nil,
                    hash: String? = nil, first: Int? = nil, last: Int? = nil) {
            self.title = title
            self.paper = paper
            self.kind = kind
            self.task = task
            self.hash = hash
            self.first = first
            self.last = last
        }
    }

    public private(set) var origin: Origin
    public let digest: String
    public let pages, bytes: Int
    public let added: Date
    public var page = 1
    public var x: Double?
    public var y: Double?
    public var widthRatio: Double?
    public var region: Int?
    public var visited: Int = 0

    public init(origin: Origin, digest: String, pages: Int, bytes: Int, added: Date) {
        self.origin = origin
        self.digest = digest
        self.pages = pages
        self.bytes = bytes
        self.added = added
    }

    public var source: String { origin.hash ?? digest }
    public var id: String { [origin.paper ?? "", origin.task ?? "", origin.kind.rawValue, digest].joined(separator: "/") }
    public var start: Int { origin.first ?? 1 }
    public var end: Int { start + pages - 1 }
    public var point: PDFPoint? {
        guard let x, let y else { return nil }
        return PDFPoint(x: x, y: y)
    }

    /// Associate an unassigned local original without modifying its bytes or
    /// carrying a translation task across unrelated records.
    public func associated(with paper: Paper) throws -> Self {
        guard origin.kind == .original, origin.paper == nil, isPaperID(paper.id) else { throw LibraryError.invalid }
        var updated = self
        updated.origin = Origin(title: paper.title, paper: paper.id, hash: origin.hash)
        return updated
    }

    public func startPosition(in entry: LibraryEntry?) -> ReadingViewport {
        guard let saved = entry?.pdfPosition?.match(source, first: origin.first, last: origin.last),
              saved.at > visited, let place = position(for: saved) else {
            return ReadingViewport(page: page, point: point, widthRatio: widthRatio, region: region)
        }
        return place
    }

    public func position(for saved: PDFPosition) -> ReadingViewport? {
        guard saved.sha256 == source && (start...end).contains(saved.page) else { return nil }
        let number = saved.page - start + 1
        guard let copy = saved.copy, copy.id == origin.task, let focus = copy.point else {
            return ReadingViewport(page: number)
        }
        let target = copy.kind == origin.kind.rawValue ? focus : focus.mirrored(fromSpread: copy.kind == "bilingual")
        return ReadingViewport(page: number, point: target)
    }
}

public extension String {
    var isDigest: Bool { utf8.count == 64 && utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) } }
}
