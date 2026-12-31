import Foundation

/// 'start' and 'end' are the SDK's Unicode scalar offsets into the original
/// field. They are neither NSString UTF-16 offsets nor Swift character counts.
public struct SearchMatch: Hashable, Sendable, Decodable {
    public let field, term: String
    public let expanded: Bool?
    public let start, end: Int?
    public let text: String?
    public let author_index: Int?
}

public struct SearchEvidence: Sendable {
    public struct Snippet: Sendable {
        public let before, hit, after: String
    }
    public let matches: [SearchMatch]
    public let excerpt: Snippet?

    init(matches: [SearchMatch], paper: Paper) {
        self.matches = matches
        guard let abstract = paper.abstract,
              let match = matches.first(where: { $0.field == "abstract" }),
              let start = match.start, let end = match.end, let text = match.text else { excerpt = nil; return }
        let scalars = abstract.unicodeScalars
        let left = scalars.index(scalars.startIndex, offsetBy: start)
        let right = scalars.index(scalars.startIndex, offsetBy: end)
        let preceding = scalars[..<left].suffix(46)
        let following = scalars[right...].prefix(118)
        let prefix = preceding.startIndex == scalars.startIndex ? String(preceding) :
            "…" + String(preceding.drop(while: { !$0.properties.isWhitespace }).dropFirst())
        let suffix = String(following) + (following.endIndex == scalars.endIndex ? "" : "…")
        excerpt = Snippet(before: prefix, hit: text, after: suffix)
    }
}

private struct WordLocation {
    let term: String
    let lower, upper: Int
}

private extension Lexicon {
    /// Align compatible, composed and case-folded text through shared NFKD
    /// positions. A regex match may span several original scalars or a ligature.
    func spans(_ original: String) throws -> [WordLocation] {
        let ascii = original.utf8.allSatisfy { $0 < 128 }
        let value = ascii ? original.lowercased() : normalize(original)
        let string = value as NSString
        var offsets = [(Int, Int)]()
        if !ascii {
            func width(_ scalar: Unicode.Scalar) -> Int {
                scalar.isASCII ? 1 : String(scalar).decomposedStringWithCompatibilityMapping.unicodeScalars.count
            }
            var decomposed = [Int]()
            for (i, scalar) in original.unicodeScalars.enumerated() {
                decomposed.append(contentsOf: repeatElement(i, count: width(scalar)))
            }
            var cursor = 0
            for scalar in original.precomposedStringWithCompatibilityMapping.unicodeScalars {
                let end = cursor + width(scalar)
                guard end > cursor && end <= decomposed.count else { throw CatalogError.integrity }
                let length = scalar.isASCII ? 1 : (exceptions[String(scalar)] ?? String(scalar).lowercased()).utf16.count
                let source = (decomposed[cursor], decomposed[end - 1] + 1)
                offsets.append(contentsOf: repeatElement(source, count: length))
                cursor = end
            }
            guard offsets.count == string.length else { throw CatalogError.integrity }
        }
        let range = NSRange(location: 0, length: string.length)
        return Self.token.matches(in: value, range: range).map { m in
            let raw = string.substring(with: m.range)
            let word = greek[raw] ?? forms[raw] ?? raw
            let start = m.range.location, end = NSMaxRange(m.range)
            return WordLocation(term: word, lower: ascii ? start : offsets[start].0, upper: ascii ? end : offsets[end-1].1)
        }
    }
}

private struct FieldTokens {
    let field: String
    let value: String
    let author: Int?
    let words: [WordLocation]

    func find(_ terms: [String], original: Bool) -> (offset: Int, match: SearchMatch)? {
        guard let first = terms.first, terms.count <= words.count else { return nil }
        for offset in 0...(words.count - terms.count) where words[offset].term == first {
            guard terms.indices.dropFirst().allSatisfy({ words[offset + $0].term == terms[$0] }) else { continue }
            let start = words[offset].lower, end = words[offset + terms.count - 1].upper
            let source = value.unicodeScalars
            let a = source.index(source.startIndex, offsetBy: start)
            let b = source.index(a, offsetBy: end - start)
            let match = SearchMatch(field: field, term: terms.joined(separator: " "), expanded: !original,
                                    start: start, end: end, text: String(source[a..<b]), author_index: author)
            return (offset, match)
        }
        return nil
    }
}

extension PositionalIndex {
    private func variants(_ atom: Atom, support: [Atom]) throws -> [([String], Bool)] {
        if atom.prefix { return try archive.completions(atom.terms[0]).map { ([$0], true) } }
        var variants = [(atom.terms, true)]
        if let other = atom.inflection { variants.append(([other], false)) }
        if !atom.alias.isEmpty { variants.append((atom.alias, false)) }
        for sibling in support {
            variants.append((sibling.terms, false))
            if let other = sibling.inflection { variants.append(([other], false)) }
        }
        return variants
    }

    func evidence(_ paper: Paper, result: Ranked) throws -> SearchEvidence {
        if result.exact {
            return SearchEvidence(matches: [SearchMatch(field: "identifier", term: paper.id, expanded: nil,
                start: nil, end: nil, text: nil, author_index: nil)], paper: paper)
        }
        let expr = result.expression
        func tokens(_ field: String, _ value: String, _ author: Int? = nil) throws -> FieldTokens {
            FieldTokens(field: field, value: value, author: author, words: try lexicon.spans(value))
        }
        let mask = expr.groups.joined().reduce(expr.author.isEmpty ? 0 : 8) { $0 | $1.fields }
        let authors = mask & 8 == 0 ? [] : try paper.authors.enumerated().map { try tokens("author", $0.element, $0.offset) }
        let fields: [[FieldTokens]] = try [
            mask & 1 == 0 ? [] : [tokens("title", paper.title)],
            mask & 2 == 0 ? [] : [tokens("abstract", paper.abstract ?? "")],
            mask & 4 == 0 ? [] : [tokens("topic", paper.topic ?? "")],
            authors
        ]
        var output = [SearchMatch]()
        var seen = Set<SearchMatch>()
        groups: for group in expr.groups {
            var current = [SearchMatch]()
            var atoms = Set<Atom>()
            for atom in group where atoms.insert(atom).inserted {
                let prior = current.count
                for (terms, original) in try variants(atom, support: expr.support[atom] ?? []) {
                    for (i, sources) in fields.enumerated() where atom.fields & (1 << i) != 0 {
                        for source in sources {
                            if let hit = source.find(terms, original: original) { current.append(hit.match); break }
                        }
                    }
                }
                if current.count == prior && !expr.exploring { continue groups }
            }
            for match in current where seen.insert(match).inserted { output.append(match) }
        }
        if !expr.author.isEmpty {
            var best = -1, chosen = [SearchMatch]()
            for author in authors {
                var quality = 3, found = [SearchMatch]()
                for word in expr.author {
                    for spelling in [word] + (lexicon.author_spellings[word] ?? []) {
                        if let hit = author.find([spelling], original: word == spelling) {
                            quality &= (word == spelling ? 2 : 0) | (hit.offset < expr.author.count ? 1 : 0)
                            found.append(hit.match)
                            break
                        }
                    }
                }
                if found.count == expr.author.count && quality > best { best = quality; chosen = found }
            }
            for item in chosen where seen.insert(item).inserted { output.append(item) }
        }
        return SearchEvidence(matches: output, paper: paper)
    }
}
