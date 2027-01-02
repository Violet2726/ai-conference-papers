import Foundation
#if canImport(CoreGraphics)
import CoreGraphics
#endif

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

    /// Outside a readable column, frame small print at the user's text size.
    /// All measurements use one PDFView coordinate space, independent of prior zoom.
    public func framing(_ match: CGRect, on page: CGRect, viewport: CGSize,
                        lineHeight: CGFloat, preferred: CGFloat) -> Self {
        guard page.width > 0, viewport.width > 0, viewport.height > 0,
              !match.isEmpty, page.intersects(match), lineHeight.isFinite, lineHeight > 0,
              preferred.isFinite, preferred > 0 else { return self }
        let leftEdge = Double((match.minX - page.minX) / page.width)
        let rightEdge = Double((match.maxX - page.minX) / page.width)
        // A selection may cross the fold of a bilingual spread.
        let bounds = leftEdge >= x && rightEdge <= right ? self : .full
        let target = viewport.width * (lineHeight / preferred)
        // Leave breathing room for a wrapped excerpt in either orientation.
        let minimum = max(match.width / 0.9, match.height * viewport.width / (0.85 * viewport.height))
        let width = max(1 / ReadingViewport.maximumWidthRatio, Double(max(target, minimum) / page.width))
        guard width < bounds.right - bounds.x else { return bounds }
        let origin = min(bounds.right - width, max(bounds.x, (leftEdge + rightEdge - width) / 2))
        return Self(part: bounds.part, x: origin, y: bounds.y, right: origin + width, bottom: bounds.bottom)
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
        let half = max(1, w / 175)
        let cuts = w * 48 / 100...w * 52 / 100
        let start = cuts.lowerBound - half, end = cuts.upperBound + half
        var center = [UInt64](repeating: 0, count: h)
        var onLeft = [Int](repeating: 0, count: h), onRight = onLeft
        var wideLeft = [Bool](repeating: false, count: h), wideRight = wideLeft
        for y in 0..<h {
            let offset = y * w
            var low = w, high = -1, leftEnd = -1, rightStart = w
            for x in 0..<w where gray[offset + x] < 224 {
                low = min(low, x)
                high = x
                if x >= start && x <= end { center[y] |= 1 << (x - start) }
                if x < w / 2 { onLeft[y] += 1; leftEnd = x }
                else { onRight[y] += 1; rightStart = min(rightStart, x) }
            }
            wideLeft[y] = low < w * 28 / 100 && leftEnd >= w * 34 / 100
            wideRight[y] = high > w * 72 / 100 && rightStart <= w * 66 / 100
        }

        // A heading or table that crosses the gutter must stay intact. Group
        // connected ink vertically for those boundaries. Text density is measured
        // separately on each side because their baselines need not be aligned.
        struct Band { let top, bottom: Int; let mask: UInt64 }
        var bands = [Band]()
        var row = 0
        while row < h {
            if onLeft[row] + onRight[row] == 0 { row += 1; continue }
            let top = row
            var mask: UInt64 = 0
            while row < h && onLeft[row] + onRight[row] > 0 { mask |= center[row]; row += 1 }
            bands.append(Band(top: top, bottom: row, mask: mask))
        }

        func hasLines(in rows: Range<Int>, ink: [Int], wide: [Bool]) -> Bool {
            // Two adjacent figures can have a perfect gutter. Only count
            // separated, text-height strokes extending across the column.
            var runs = 0, filled = 0, length = 0, span = 0
            for y in rows.lowerBound...rows.upperBound {
                if y < rows.upperBound && ink[y] >= max(4, w / 35) {
                    length += 1
                    if wide[y] { span += 1 }
                } else if length > 0 {
                    if length <= max(4, w / 32) && span >= max(1, w / 210) {
                        runs += 1
                        filled += span
                    }
                    length = 0
                    span = 0
                }
            }
            return runs >= 7 && filled > max(h / 20, rows.count / 6)
        }

        var best = [Range<Int>](), cut = w / 2, bestScore = 0
        for mid in cuts {
            let mask = (UInt64(1 << (2 * half + 1)) - 1) << (mid - start - half)
            var first = 0, score = -4 * abs(mid - w / 2)
            var blocks = [Range<Int>]()
            for i in 0...bands.count {
                guard i == bands.count || bands[i].mask & mask != 0 else { continue }
                defer { first = i + 1 }
                guard i > first else { continue }
                let rows = bands[first].top..<bands[i - 1].bottom
                guard rows.count >= h / 5,
                      hasLines(in: rows, ink: onLeft, wide: wideLeft),
                      hasLines(in: rows, ink: onRight, wide: wideRight) else { continue }
                blocks.append(first..<i)
                score += rows.count
            }
            if score > bestScore { best = blocks; cut = mid; bestScore = score }
        }
        guard !best.isEmpty else { return [.full] }

        var result = [ReadingRegion]()
        func append(_ part: ReadingRegion.Part, _ range: Range<Int>, _ x: Range<Int>) {
            guard let first = range.first, let last = range.last else { return }
            var l = w, r = 0, t = h, b = 0
            for y in bands[first].top..<bands[last].bottom {
                for column in x where gray[y * w + column] < 224 {
                    t = min(t, y)
                    b = y + 1
                    l = min(l, column)
                    r = max(r, column + 1)
                }
            }
            guard l < r, t < b else { return }
            if part == .span {
                // Do not make an isolated, centred page number a reading stop.
                if t > 9 * h / 10, b - t < h / 40, l > 2 * w / 5, r < 3 * w / 5 { return }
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
        var from = 0
        for block in best {
            append(.span, from..<block.lowerBound, 0..<w)
            append(.left, block, 0..<cut)
            append(.right, block, cut..<w)
            from = block.upperBound
        }
        append(.span, from..<bands.count, 0..<w)
        return result.count >= 2 ? result : [.full]
    }
}
