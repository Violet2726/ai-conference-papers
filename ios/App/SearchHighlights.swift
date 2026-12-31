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

extension SearchEvidence {
    func highlight(_ text: String, in field: String) -> AttributedString {
        let offsets = matches.compactMap { match -> Range<Int>? in
            guard match.field == field, let start = match.start, let end = match.end,
                  start >= 0, start < end, end <= text.unicodeScalars.count else { return nil }
            return start..<end
        }.sorted { $0.lowerBound < $1.lowerBound }
        guard !offsets.isEmpty else { return AttributedString(text) }
        let scalars = text.unicodeScalars
        var result = AttributedString()
        var cursor = scalars.startIndex
        for range in offsets {
            let a = max(cursor, scalars.index(scalars.startIndex, offsetBy: range.lowerBound))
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
        let visible = matches.filter { $0.field != "identifier" }
        if !visible.isEmpty {
            Section("命中依据") {
                ForEach(visible, id: \.self) { hit in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(hit.fieldLabel + (hit.expanded == true ? " · 扩展匹配" : ""))
                            .font(.caption).foregroundStyle(.secondary)
                        if let author = hit.author_index, paper.authors.indices.contains(author) {
                            Text(verbatim: paper.authors[author])
                        } else {
                            Text(verbatim: hit.text ?? hit.term)
                        }
                    }
                }
            }
        }
    }
}
