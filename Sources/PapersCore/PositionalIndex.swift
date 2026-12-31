import Foundation

struct Facets {
    struct Values: Decodable {
        let edition, status: [String]
        let track, topic, presentation: [String?]
    }
    struct Columns {
        let edition, status, track, topic, presentation, abstract_words, title_words: [UInt16]
    }
    let values: Values
    let columns: Columns
}

/// Scores are in thousandths. A document with a zero score has no match.
struct Scores {
    var values: [Int32]
    var ids = [Int]()
    var idf = 0
    var unmatched = [String]()
    init(_ count: Int) { values = .init(repeating: 0, count: count) }
    subscript(_ i: Int) -> Int {
        get { Int(values[i]) }
        set { values[i] = Int32(newValue) }
    }
}

/// Bounded by decoded storage, including very common words and long browsing sessions.
private struct Cache<Key: Hashable, Value> {
    let budget: Int
    private var entries: [Key: (Value, Int)] = [:]
    private var order: [Key] = []
    private var used = 0

    init(_ budget: Int) { self.budget = budget }
    mutating func fetch(_ key: Key) -> Value? {
        guard let entry = entries[key] else { return nil }
        order.removeAll { $0 == key }
        order.append(key)
        return entry.0
    }

    mutating func put(_ key: Key, _ value: Value, bytes: Int) {
        guard bytes <= budget else { return }
        while used + bytes > budget || order.count >= 256 {
            used -= entries.removeValue(forKey: order.removeFirst())!.1
        }
        entries[key] = (value, bytes)
        order.append(key)
        used += bytes
    }
}

final class PositionalIndex {
    let facets: Facets
    let lexicon: Lexicon
    let count: Int
    let archive: Archive
    let titleNorm, abstractNorm: [Double]
    private var terms = Cache<String, [Int]>(16 << 20)
    private var scored = Cache<Atom, Scores>(12 << 20)

    init(archive: Archive, info: CatalogInfo) throws {
        self.archive = archive
        count = info.records
        lexicon = try archive.decode("lexicon")
        func column(_ key: String) throws -> [UInt16] {
            try archive.integers("column/" + key, count: info.records)
        }
        facets = try Facets(values: archive.decode("labels"), columns: .init(
            edition: column("edition"), status: column("status"), track: column("track"), topic: column("topic"),
            presentation: column("presentation"), abstract_words: column("abstract_words"), title_words: column("title_words")
        ))
        let c = facets.columns, v = facets.values
        guard v.edition == info.editions.map(\.key),
              [c.edition, c.status, c.track, c.topic, c.presentation, c.abstract_words, c.title_words]
                .allSatisfy({ $0.count == info.records }),
              zip([c.edition, c.status, c.track, c.topic, c.presentation],
                  [v.edition.count, v.status.count, v.track.count, v.topic.count, v.presentation.count])
                .allSatisfy({ Int($0.max() ?? 0) < $1 }) else { throw CatalogError.integrity }
        func factors(_ lengths: [UInt16], _ weight: Double, _ b: Double) -> [Double] {
            let sum = lengths.reduce(0) { $0 + Int($1) }
            let mean = sum == 0 ? 1 : Double(sum) / Double(lengths.count)
            return (0...Int(lengths.max() ?? 0)).map { weight / (1 - b + b * Double($0) / mean) }
        }
        titleNorm = factors(c.title_words, 4, 0.3)
        abstractNorm = factors(c.abstract_words, 1, 0.7)
    }

    func term(_ word: String) throws -> [Int] {
        if let result = terms.fetch(word) { return result }
        try Task.checkCancellation()
        let result = try archive.positions(word, count: count)
        terms.put(word, result, bytes: result.capacity * 8)
        return result
    }

    // Begin with the rarest term. Positions encode ordinal, field, author and offset.
    private func starts(_ words: [String]) throws -> [Int] {
        guard let first = words.first else { return [] }
        if words.count == 1 { return try term(first) }
        let order = try words.enumerated().map { (index, word) in (index, try term(word).count) }
            .sorted { $0.1 < $1.1 }
        let anchor = order[0].0
        var matches = try term(words[anchor])
        for (offset, _) in order.dropFirst() {
            if matches.isEmpty { break }
            let positions = try term(words[offset])
            let shift = offset - anchor
            var cursor = 0
            let sparse = matches.count * 10 < positions.count
            matches = matches.filter { p in
                let target = p + shift
                if sparse { return positions.hasPosition(target) }
                while cursor < positions.count && positions[cursor] < target { cursor += 1 }
                return cursor < positions.count && positions[cursor] == target
            }
        }
        return anchor == 0 ? matches : matches.map { $0 - anchor }
    }

    private func idf(_ size: Int) -> Int {
        max(1, Int(1000 * log(Double(count + 1) / (Double(size) + 0.5)) + 0.5))
    }

    private func accumulate(_ words: [String], fields: Int, scale: Double, into scores: inout Scores) throws {
        var previous = -1, title = 0, abstract = 0, flags = 0
        let c = facets.columns
        func finish(_ n: Int, _ out: inout Scores) {
            if n < 0 { return }
            if out[n] == 0 { out.ids.append(n) }
            let value = Double(title) * titleNorm[Int(c.title_words[n])]
                + Double(abstract) * abstractNorm[Int(c.abstract_words[n])] + Double(flags.nonzeroBitCount)
            out[n] = max(out[n], 1, Int(scale * value / (value + 2) + 0.5))
        }
        for start in try starts(words) {
            let local = start & 65535, field = local >> 14
            guard fields & (1 << field) != 0, (local & 16383) + words.count <= 16384,
                  field != 3 || local % 32 + words.count <= 32 else { continue }
            let n = start >> 16
            if n != previous {
                finish(previous, &scores)
                previous = n
                title = 0
                abstract = 0
                flags = 0
            }
            switch field {
            case 0: title += 1
            case 1: abstract += 1
            default: flags |= 1 << field
            }
        }
        finish(previous, &scores)
    }

    func score(_ atom: Atom) throws -> Scores {
        try Task.checkCancellation()
        if let hit = scored.fetch(atom) { return hit }
        var result = Scores(count)
        if !atom.alias.isEmpty {
            var literal = atom
            literal.alias = []
            result = try score(literal)
            let alias = try score(Atom(terms: atom.alias, fields: atom.fields))
            for n in alias.ids {
                if result[n] == 0 { result.ids.append(n) }
                result[n] += alias[n]
            }
            if !result.ids.isEmpty { result.idf = idf(result.ids.count) }
        } else {
            let variants = atom.prefix ? try archive.completions(atom.terms[0]).map { [$0] } : [atom.terms]
            for variant in variants { try accumulate(variant, fields: atom.fields, scale: 3000, into: &result) }
            if let other = atom.inflection { try accumulate([other], fields: atom.fields, scale: 2550, into: &result) }
            if !result.ids.isEmpty {
                result.idf = idf(result.ids.count)
                for n in result.ids { result[n] = max(1, (result[n] * result.idf + 500) / 1000) }
            }
        }
        scored.put(atom, result, bytes: result.ids.capacity * 8 + result.values.capacity * 4)
        return result
    }

    func author(_ words: [String]) throws -> Scores {
        var people: [Int: Int]?
        for word in words {
            var matches = [Int: Int]()
            for spelling in [word] + (lexicon.author_spellings[word] ?? []) {
                for p in try term(spelling) where (p & 65535) >= 49152 {
                    let person = p / 32
                    if people != nil && people?[person] == nil { continue }
                    let quality = (spelling == word ? 2 : 0) | (p % 32 < words.count ? 1 : 0)
                    matches[person] = max(matches[person] ?? -1, quality)
                }
            }
            if let people {
                for person in matches.keys { matches[person]! &= people[person]! }
            }
            people = matches
            if matches.isEmpty { break }
        }
        var result = Scores(count)
        for (person, quality) in people ?? [:] {
            let n = person / 2048
            if result[n] == 0 { result.ids.append(n) }
            result[n] = max(result[n], 1 + quality)
        }
        return result
    }
}

extension Array where Element == Int {
    func hasPosition(_ value: Int) -> Bool {
        var low = 0, high = count
        while low < high {
            let mid = (low + high) / 2
            if self[mid] < value { low = mid + 1 } else { high = mid }
        }
        return low < count && self[low] == value
    }
}
