import Foundation

/// Top-down fractions of the displayed crop box. These are camera targets, never crops.
public struct ReadingRegion: Sendable, Equatable {
    public enum Part: Sendable { case page, span, left, right }
    public let part: Part
    public let x, y, right, bottom: Double
    public static let full = Self(part: .page, x: 0, y: 0, right: 1, bottom: 1)

    public init(part: Part, x: Double, y: Double, right: Double, bottom: Double) {
        self.part = part
        self.x = x
        self.y = y
        self.right = right
        self.bottom = bottom
    }

    public func inSpread(translated: Bool) -> Self {
        let start = translated ? 0.5 : 0.0
        return Self(part: part, x: start + x / 2, y: y, right: start + right / 2, bottom: bottom)
    }

    public func contains(_ point: PDFPoint) -> Bool {
        point.x >= x && point.x <= right && point.y >= y && point.y <= bottom
    }
}

public extension PDFPoint {
    func mirrored(fromSpread: Bool) -> Self {
        Self(x: fromSpread ? 2 * x - (x >= 0.5 ? 1 : 0) : (1 + x) / 2, y: y)
    }
}

public enum ReadingLayout {
    /// Measure ink in a small grayscale rendering. Consider only a sustained blank strip
    /// through paired text lines. Keep spanning titles and tables separate, in page order.
    public static func regions(gray: [UInt8], width w: Int, height h: Int, characters: Int) -> [ReadingRegion] {
        guard w >= 120, w <= 1024, h >= w, h <= 2048, gray.count == w * h, characters >= 250 else {
            return [.full]
        }
        var low = [Int](repeating: w, count: h), high = [Int](repeating: -1, count: h)
        let start = w * 46 / 100, end = w - start
        var center = [UInt64](repeating: 0, count: h)
        guard end - start <= 62 else { return [.full] }
        for y in 0..<h {
            let offset = y * w
            for x in 0..<w where gray[offset + x] < 224 {
                low[y] = min(low[y], x)
                high[y] = x
                if x >= start && x <= end { center[y] |= 1 << (x - start) }
            }
        }

        struct Line {
            let top, bottom, left, right: Int
            let mask: UInt64
        }
        var lines = [Line]()
        var row = 0
        while row < h {
            if high[row] < 0 { row += 1; continue }
            let top = row
            var left = w, right = 0
            var mask: UInt64 = 0
            while row < h && high[row] >= 0 {
                left = min(left, low[row])
                right = max(right, high[row] + 1)
                mask |= center[row]
                row += 1
            }
            lines.append(Line(top: top, bottom: row, left: left, right: right, mask: mask))
        }
        guard lines.count > 7 else { return [.full] }
        var best: (score: Int, start: Int, until: Int, cut: Int)?
        let half = max(1, w / 175)
        for mid in w * 48 / 100...w * 52 / 100 {
            let mask = (UInt64(1 << (2 * half + 1)) - 1) << (mid - start - half)
            var first = 0
            for i in 0...lines.count {
                guard i == lines.count || lines[i].mask & mask != 0 else { continue }
                defer { first = i + 1 }
                guard i - first >= 7 else { continue }
                let segment = lines[first..<i]
                let height = lines[i - 1].bottom - lines[first].top
                guard height >= h / 5 else { continue }
                // Both sides must include real paragraphs, not just a pair of edge marks.
                var left = 0, right = 0
                for line in segment where line.bottom - line.top < h / 16 {
                    if line.left < w * 28 / 100 && line.right > w * 34 / 100 { left += 1 }
                    if line.right > w * 72 / 100 && line.left < w * 66 / 100 { right += 1 }
                }
                guard min(left, right) >= 6 else { continue }
                var leftRows = 0, rightRows = 0
                for y in lines[first].top..<lines[i - 1].bottom {
                    if low[y] < w * 28 / 100 && (w * 28 / 100..<mid - half).contains(where: { gray[y * w + $0] < 224 }) { leftRows += 1 }
                    if high[y] > w * 72 / 100 && (mid + half..<w * 72 / 100).contains(where: { gray[y * w + $0] < 224 }) { rightRows += 1 }
                }
                guard min(leftRows, rightRows) > max(h / 20, height / 6) else { continue }
                let score = height - 4 * abs(mid - w / 2)
                if score > best?.score ?? 0 { best = (score, first, i, mid) }
            }
        }
        guard let best else { return [.full] }

        var result = [ReadingRegion]()
        func append(_ part: ReadingRegion.Part, _ range: Range<Int>, _ x: Range<Int>) {
            guard let first = range.first, let last = range.last else { return }
            var l = w, r = 0, t = h, b = 0
            for y in lines[first].top..<lines[last].bottom {
                for column in x where gray[y * w + column] < 224 {
                    t = min(t, y)
                    b = y + 1
                    l = min(l, column)
                    r = max(r, column + 1)
                }
            }
            guard l < r, t < b else { return }
            if part == .span {
                l = min(l, w / 10)
                r = max(r, 9 * w / 10)
            }
            let padding = max(w / 65, 3)
            result.append(ReadingRegion(
                part: part, x: Double(max(0, l - padding)) / Double(w),
                y: Double(max(0, t - padding)) / Double(h),
                right: Double(min(w, r + padding)) / Double(w),
                bottom: Double(min(h, b + padding)) / Double(h)
            ))
        }
        append(.span, 0..<best.start, 0..<w)
        append(.left, best.start..<best.until, 0..<best.cut)
        append(.right, best.start..<best.until, best.cut..<w)
        append(.span, best.until..<lines.count, 0..<w)
        return result.count >= 2 ? result : [.full]
    }
}
