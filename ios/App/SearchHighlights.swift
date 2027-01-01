import SwiftUI
import PapersCore

extension SearchMatch {
    var fieldLabel: String {
        switch field {
        case "title": "标题"
        case "abstract": "摘要"
        case "topic": "主题"
        case "author": "作者"
        default: "标识"
        }
    }
}

private extension Array where Element == SearchMatch {
    func highlighted(_ text: String) -> AttributedString {
        let offsets = compactMap { match -> Range<Int>? in
            guard let start = match.start, let end = match.end,
                  start >= 0, start < end, end <= text.unicodeScalars.count else { return nil }
            return start..<end
        }.sorted { $0.lowerBound < $1.lowerBound }
        guard !offsets.isEmpty else { return AttributedString(text) }
        let scalars = text.unicodeScalars
        var result = AttributedString()
        var cursor = scalars.startIndex
        for range in offsets {
            let a = Swift.max(cursor, scalars.index(scalars.startIndex, offsetBy: range.lowerBound))
            let b = scalars.index(scalars.startIndex, offsetBy: range.upperBound)
            guard a < b else { continue }
            result.append(AttributedString(String(scalars[cursor..<a])))
            var hit = AttributedString(String(scalars[a..<b]))
            hit.foregroundColor = Color.accentColor
            hit.inlinePresentationIntent = .stronglyEmphasized
            result.append(hit)
            cursor = b
        }
        result.append(AttributedString(String(scalars[cursor...])))
        return result
    }
}

extension SearchEvidence {
    func highlight(_ text: String, in field: String) -> AttributedString {
        matches.filter { $0.field == field }.highlighted(text)
    }

    /// Avoid repeating words already visible in the title.
    var abstractLine: AttributedString? {
        guard let excerpt, !matches.contains(where: { $0.field == "title" }) else { return nil }
        var line = AttributedString(excerpt.before)
        var highlight = AttributedString(excerpt.hit)
        highlight.inlinePresentationIntent = .stronglyEmphasized
        highlight.foregroundColor = Color.accentColor
        line.append(highlight)
        line.append(AttributedString(excerpt.after))
        return line
    }
}

struct MatchedFields: View {
    let matches: [SearchMatch]
    let paper: Paper

    var body: some View {
        let visible = SearchEvidence.rows(matches, authors: paper.authors)
        if !visible.isEmpty {
            Section("命中依据") {
                ForEach(visible.indices, id: \.self) { index in
                    switch visible[index] {
                    case .author(let credit, let hits):
                        VStack(alignment: .leading, spacing: 4) {
                            let expanded = hits.contains { $0.expanded == true }
                            Text("第 \(credit + 1) 位作者" + (expanded ? " · 扩展匹配" : ""))
                                .font(.caption).foregroundStyle(.secondary)
                            Text(hits.highlighted(paper.authors[credit]))
                        }
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("authorEvidence-\(credit)")
                    case .field(let hit):
                        VStack(alignment: .leading, spacing: 4) {
                            Text(hit.fieldLabel + (hit.expanded == true ? " · 扩展匹配" : ""))
                                .font(.caption).foregroundStyle(.secondary)
                            Text(verbatim: hit.text ?? hit.term)
                        }
                    }
                }
            }
        }
    }
}
