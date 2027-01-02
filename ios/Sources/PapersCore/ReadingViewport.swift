import Foundation

/// Device-local geometry. Only the normalized point and source page belong
/// in the web library. A PDFKit scale factor in points is specific to one screen.
public struct ReadingViewport: Sendable, Equatable {
    public let page: Int
    public let point: PDFPoint?
    public static let maximumWidthRatio = 12.0
    public let widthRatio: Double?
    public let region: Int?

    public init(page: Int, point: PDFPoint? = nil, widthRatio: Double? = nil, region: Int? = nil) {
        self.page = page
        self.point = point
        self.widthRatio = widthRatio.flatMap { $0.isFinite && $0 > 0 ? min(Self.maximumWidthRatio, max(0.92, $0)) : nil }
        self.region = region.flatMap { $0 >= 0 ? $0 : nil }
    }

    public func near(_ other: Self) -> Bool {
        guard page == other.page, region == other.region,
              abs((widthRatio ?? 0) - (other.widthRatio ?? 0)) < 0.01 else { return false }
        guard let lhs = point, let rhs = other.point else { return point == other.point }
        return abs(lhs.x - rhs.x) < 0.003 && abs(lhs.y - rhs.y) < 0.003
    }

    /// On a spread, the viewport centre identifies the side after a pan.
    /// A fitted sheet or a centre on the fold leaves the last choice intact.
    public var translatedHalf: Bool? {
        guard let point, let widthRatio, widthRatio > 1, point.x != 0.5 else { return nil }
        return point.x > 0.5
    }

    public func centeredRegion(in regions: [ReadingRegion]) -> Int? {
        guard let point else { return nil }
        if let region, regions.indices.contains(region), regions[region].contains(point) { return region }
        return regions.firstIndex { $0.contains(point) }
    }

    /// Keep the same area on the matching source page. Original pages occupy
    /// the left half of a bilingual sheet and translations occupy the right.
    public func mapped(to page: Int, fromSpread: Bool, toSpread: Bool, translated: Bool) -> Self {
        let next = point.map { focus in
            let local = fromSpread ? focus.mirrored(fromSpread: true) : focus
            return toSpread ? PDFPoint(x: (local.x + (translated ? 1 : 0)) / 2, y: local.y) : local
        }
        let side = toSpread && translated ? PDFPoint(x: 0.75, y: 0) : nil
        let ratio = widthRatio.map { $0 / (fromSpread ? 2 : 1) * (toSpread ? 2 : 1) }
        // Layout and line breaks can change between files. Re-detect the
        // column at the new point rather than carrying a region index over.
        return ReadingViewport(page: page, point: next ?? side, widthRatio: ratio)
    }
}

/// Session-only history for jumps, independent of normal page turns and panning.
public struct ReadingTrail: Sendable {
    private var previous = [ReadingViewport]()
    private var next = [ReadingViewport]()
    public init() {}
    public var canReturn: Bool { !previous.isEmpty }
    public var canAdvance: Bool { !next.isEmpty }

    public mutating func leave(_ point: ReadingViewport) {
        next.removeAll(keepingCapacity: true)
        guard previous.last?.near(point) != true else { return }
        if previous.count >= 32 { previous.removeFirst() }
        previous.append(point)
    }

    public mutating func back(from current: ReadingViewport) -> ReadingViewport? {
        while let target = previous.popLast() {
            guard !target.near(current) else { continue }
            next.append(current)
            return target
        }
        return nil
    }

    public mutating func forward(from current: ReadingViewport) -> ReadingViewport? {
        while let target = next.popLast() {
            guard !target.near(current) else { continue }
            previous.append(current)
            return target
        }
        return nil
    }
}
