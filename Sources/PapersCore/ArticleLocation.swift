import Foundation

/// A normalized location in a semantic section can be applied after a
/// Dynamic Type change, or when switching between the web page and iPhone.
public struct ArticleLayout: Sendable {
    public enum Section: String, Sendable { case page = ".reader-page", abstract = ".abstract-block", notes = ".notes-area" }
    private var sections = [Section: Range<Double>]()
    public init() {}

    public mutating func locate(_ section: Section, top: Double, height: Double) {
        guard top.isFinite, height.isFinite, height > 0, (top + height).isFinite else {
            sections[section] = nil
            return
        }
        sections[section] = top..<(top + height)
    }

    public func capture(top: Double, snapshot: String, at: Int) -> LibraryEntry.Position? {
        guard top.isFinite else { return nil }
        for section in [Section.notes, .abstract, .page] {
            guard let span = sections[section], section == .page || span.lowerBound <= top + 1 else { continue }
            let ratio = (top - span.lowerBound) / (span.upperBound - span.lowerBound)
            return .init(snapshot: snapshot, section: section.rawValue, ratio: min(1, max(0, ratio)), at: at)
        }
        return nil
    }

    public func offset(for point: LibraryEntry.Position, snapshot: String) -> Double? {
        guard point.snapshot == snapshot, let name = Section(rawValue: point.section),
              let span = sections[name], (0...1).contains(point.ratio) else { return nil }
        return max(0, span.lowerBound + point.ratio * (span.upperBound - span.lowerBound))
    }
}
