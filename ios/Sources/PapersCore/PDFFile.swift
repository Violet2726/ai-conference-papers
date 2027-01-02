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
        public var review: TranslationJob.Quality?

        public init(title: String, paper: String? = nil, kind: PDFKind = .original, task: String? = nil,
                    hash: String? = nil, first: Int? = nil, last: Int? = nil, review: TranslationJob.Quality? = nil) {
            self.title = title
            self.paper = paper
            self.kind = kind
            self.task = task
            self.hash = hash
            self.first = first
            self.last = last
            self.review = review?.offline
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
    public var end: Int { sourcePage(for: pages) }

    /// File navigation is one-based within the PDF. Excerpts, review
    /// evidence and synchronized positions use the original page number.
    public func sourcePage(for local: Int) -> Int { start + local - 1 }

    public func localPage(for source: Int) -> Int? {
        guard source >= start, source <= end else { return nil }
        return source - start + 1
    }

    /// A verified second download can add the report to an older local
    /// copy. It must not relabel a restored file or reset reading progress.
    public func refreshed(by copy: Self) throws -> Self {
        guard id == copy.id, source == copy.source, origin.first == copy.origin.first, origin.last == copy.origin.last,
              pages == copy.pages, bytes == copy.bytes else { throw LibraryError.invalid }
        var updated = self
        if let review = copy.origin.review { updated.origin.review = review }
        return updated
    }

    public var point: PDFPoint? {
        guard let x, let y else { return nil }
        return PDFPoint(x: x, y: y)
    }

    /// A previously linked original requires explicit confirmation of its
    /// old paper ID. Derived files never change task or source association.
    public func associated(with paper: Paper, replacing previous: String? = nil) throws -> Self {
        guard origin.kind == .original, origin.task == nil, source == digest,
              origin.paper == previous, paper.id != previous, isPaperID(paper.id)
        else { throw LibraryError.invalid }
        var updated = self
        updated.origin = Origin(title: paper.title, paper: paper.id, hash: origin.hash)
        return updated
    }

    /// A matching title or publication is insufficient. Versions must
    /// come from the exact source bytes and not move notes to another paper.
    public func sharesSource(with other: PDFFile) -> Bool {
        guard source == other.source else { return false }
        if let a = origin.paper, let b = other.origin.paper { return a == b }
        return true
    }

    public func position(from other: PDFFile, viewport: ReadingViewport, translated: Bool) -> ReadingViewport? {
        guard sharesSource(with: other), viewport.page > 0, viewport.page <= other.pages,
              let local = localPage(for: other.sourcePage(for: viewport.page)) else { return nil }
        return viewport.mapped(to: local, fromSpread: other.origin.kind == .bilingual,
                               toSpread: origin.kind == .bilingual, translated: translated)
    }

    /// Use a fresh single-scope grant for this opening only. Reject an
    /// overlapping but distinct excerpt even if it contains the same page.
    public func opening(at hint: PDFPosition) -> PDFFile {
        guard hint.others == nil, hint.at > visited,
              hint.first == nil || (hint.first == origin.first && hint.last == origin.last),
              let location = position(for: hint) else { return self }
        var next = self
        next.page = location.page
        next.visited = hint.at
        next.x = location.point?.x
        next.y = location.point?.y
        next.region = nil
        next.widthRatio = nil
        return next
    }

    public func startPosition(in entry: LibraryEntry?) -> ReadingViewport {
        guard let saved = entry?.pdfPosition?.match(source, first: origin.first, last: origin.last),
              saved.at > visited, let place = position(for: saved) else {
            return ReadingViewport(page: page, point: point, widthRatio: widthRatio, region: region)
        }
        return place
    }

    public func position(for saved: PDFPosition) -> ReadingViewport? {
        guard saved.sha256 == source, let number = localPage(for: saved.page) else { return nil }
        guard let copy = saved.copy, copy.id == origin.task, let focus = copy.point else {
            return ReadingViewport(page: number)
        }
        let target = copy.kind == origin.kind.rawValue ? focus : focus.mirrored(fromSpread: copy.kind == "bilingual")
        return ReadingViewport(page: number, point: target)
    }
}

public extension LibrarySnapshot {
    /// Page numbers can travel between renditions. Only a visit to the
    /// exact file can make that file the next reading shortcut.
    func lastVisit(_ file: PDFFile) -> Int {
        guard let id = file.origin.paper,
              let saved = entries[id]?.pdfPosition?.exact(file.source, first: file.origin.first, last: file.origin.last),
              saved.at > file.visited,
              file.localPage(for: saved.page) != nil else { return file.visited }
        if let copy = saved.copy {
            guard copy.id == file.origin.task, copy.kind == file.origin.kind.rawValue else { return file.visited }
        } else if file.origin.kind != .original { return file.visited }
        return saved.at
    }

    private typealias Visit = (file: PDFFile, at: Int)

    private func visit(_ file: PDFFile) -> Visit { (file, lastVisit(file)) }

    private func newer(_ a: Visit, _ b: Visit) -> Bool {
        if a.at != b.at { return a.at > b.at }
        if a.at > 0 {
            func scope(_ f: PDFFile) -> String {
                PDFPosition.key(f.source, first: f.origin.first, last: f.origin.last)
            }
            let left = scope(a.file), right = scope(b.file)
            if left != right { return left > right }
        }
        return a.file.added > b.file.added
    }

    func mostRecentlyRead(in files: [PDFFile]) -> PDFFile? {
        let latest = files.lazy.map(visit).min(by: newer)
        return (latest?.at ?? 0) > 0 ? latest?.file : nil
    }

    /// Each group starts with its most recently read edition. An unlinked
    /// document cannot join two papers even if both refer to the same PDF.
    func recentDownloads(in files: [PDFFile]) -> [[PDFFile]] {
        var indices = [String: Int]()
        var result = [[PDFFile]]()
        for (file, _) in files.map(visit).sorted(by: newer) {
            let key = (file.origin.paper ?? "") + "/" + file.source
            if let index = indices[key] {
                result[index].append(file)
            } else {
                indices[key] = result.count
                result.append([file])
            }
        }
        return result
    }
}

public extension String {
    var isDigest: Bool { utf8.count == 64 && utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) } }
}
