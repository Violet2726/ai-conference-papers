import Foundation

extension PositionalIndex {
    private func combine(_ group: [Atom], into branch: inout Scores, exploring: Bool) throws {
        var seen = Set<Atom>(), mass = [Int](repeating: 0, count: exploring ? count : 0), total = 0
        for atom in group where seen.insert(atom).inserted {
            let part = try score(atom)
            if exploring {
                if part.ids.isEmpty { branch.unmatched.append(atom.terms[0]) }
                total += part.idf
                for n in part.ids {
                    mass[n] += part.idf
                    branch[n] += part[n]
                }
            } else if seen.count == 1 {
                branch = part
            } else {
                var ids = [Int]()
                for n in branch.ids {
                    if part[n] == 0 { branch[n] = 0 }
                    else {
                        branch[n] += part[n]
                        ids.append(n)
                    }
                }
                branch.ids = ids
            }
        }
        guard exploring, total > 0 else { return }
        for (n, weight) in mass.enumerated() {
            if weight * 5 >= total {
                if weight == total { branch[n] += total }
                branch.ids.append(n)
            } else { branch[n] = 0 }
        }
    }

    func lexical(_ expr: Expression) throws -> Scores? {
        guard !expr.groups[0].isEmpty else { return nil }
        var result = Scores(count)
        for group in expr.groups {
            var branch = Scores(count)
            try combine(group, into: &branch, exploring: expr.exploring)
            if !branch.ids.isEmpty && (expr.groups.count > 1 || branch.ids.count > 1) {
                // Attested relative forms add evidence only to papers already admitted.
                for (atom, relatives) in expr.support {
                    let direct = try score(atom)
                    if direct.idf == 0 { continue }
                    var best = direct
                    for other in relatives {
                        let alt = try score(other)
                        if alt.idf == 0 { continue }
                        for n in alt.ids where branch[n] != 0 {
                            let value = (alt[n] * 13 * direct.idf + 10 * alt.idf) / (20 * alt.idf)
                            if value > best[n] {
                                branch[n] += value - best[n]
                                best[n] = value
                            }
                        }
                    }
                }
                for (phrase, quarters) in expr.phrases(group) {
                    let evidence = try score(phrase)
                    for n in evidence.ids where branch[n] != 0 { branch[n] += (quarters * evidence[n] + 2) / 4 }
                }
            }
            if expr.groups.count == 1 { return branch }
            for n in branch.ids {
                if result[n] == 0 { result.ids.append(n) }
                result[n] = max(branch[n], result[n])
            }
        }
        return result
    }

    func wholeTitles(_ expr: Expression, candidates: [Int]) throws -> Set<Int> {
        guard !expr.exploring, expr.groups.count == 1, expr.excluded.isEmpty,
              expr.groups[0].allSatisfy({ !$0.prefix && ($0.fields & 1) != 0 }) else { return [] }
        let words = expr.groups[0].flatMap(\.terms)
        if words.isEmpty { return [] }
        var matches = candidates.filter { facets.columns.title_words[$0] == words.count }
        for (offset, word) in words.enumerated() {
            if matches.isEmpty { break }
            let positions = try term(word)
            matches.removeAll { !positions.hasPosition($0 * 65536 + offset) }
        }
        return Set(matches)
    }
}

public enum Facet: String, CaseIterable, Sendable {
    case venues, years, tracks, topics, presentations
}

public struct SearchPage: Sendable {
    public let items: [Paper]
    public let evidence: [String: SearchEvidence]
    public let total, scope, abstracts: Int
    public let unmatched: [String]
    public let outsideScope: Bool
}

struct Ranked {
    let query: Query
    let expression: Expression
    let exact: Bool
    let ordinals: [Int]
    let scope, abstracts: Int
    let unmatched: [String]
    let outsideScope: Bool
}

extension Catalog {
    private func index() throws -> PositionalIndex {
        if let loaded { return loaded }
        let index = try PositionalIndex(archive: archive, info: info)
        loaded = index
        return index
    }

    public func releaseCaches() {
        loaded = nil
        last = nil
        clearPages()
    }

    public func search(_ query: Query, offset: Int = 0, limit: Int = 30, explaining: Bool = false) throws -> SearchPage {
        let result = try ranked(query.normalized())
        return try page(result, among: result.ordinals, offset: offset, limit: limit, explaining: explaining)
    }

    func ranked(_ normalized: Query) throws -> Ranked {
        try Task.checkCancellation()
        if let last, last.query == normalized { return last }
        let result = try rank(normalized)
        last = result
        return result
    }

    func page(_ result: Ranked, among ordinals: [Int], offset: Int, limit: Int, explaining: Bool) throws -> SearchPage {
        guard offset >= 0, (1...200).contains(limit) else { throw CatalogError.invalid("无效分页。") }
        let show = explaining && (result.exact || !result.expression.groups[0].isEmpty || !result.expression.author.isEmpty)
        let details = show && !result.exact && result.expression.groups.joined().contains { ($0.fields & 2) != 0 }
        var evidence = [String: SearchEvidence]()
        let items = try ordinals.dropFirst(offset).prefix(limit).map { n in
            try Task.checkCancellation()
            let item = try record(n, detail: details)
            if result.exact && explaining {
                evidence[item.id] = SearchEvidence(matches: [SearchMatch(field: "identifier", term: item.id, expanded: nil,
                    start: nil, end: nil, text: nil, author_index: nil)], paper: item)
            } else if show { evidence[item.id] = try index().evidence(item, result: result) }
            return item.libraryCard
        }
        return SearchPage(items: items, evidence: evidence, total: ordinals.count, scope: result.scope, abstracts: result.abstracts,
                          unmatched: result.unmatched, outsideScope: result.outsideScope)
    }

    /// SDK disjunctive counts freeze editions and ignore only the values on the requested axis.
    public func counts(for facet: Facet, in query: Query) throws -> [String: Int] {
        var q = try query.normalized()
        let index = try index(), c = index.facets.columns, v = index.facets.values
        let labels: [String?]
        let codes: [UInt16]
        switch facet {
        case .venues:
            q.venues.removeAll()
            labels = info.editions.map { $0.venue.slug }
            codes = c.edition
        case .years:
            q.years.removeAll()
            labels = info.editions.map { String($0.year) }
            codes = c.edition
        case .topics:
            q.topics.removeAll()
            labels = v.topic
            codes = c.topic
        case .tracks:
            q.tracks.removeAll()
            labels = v.track
            codes = c.track
        case .presentations:
            q.presentations.removeAll()
            labels = v.presentation
            codes = c.presentation
        }
        try Task.checkCancellation()
        let rows: [Int]
        if let last, last.query == q { rows = last.ordinals }
        else { rows = try rank(q, ordered: false).ordinals }
        var numbers = [Int](repeating: 0, count: labels.count)
        for n in rows { numbers[Int(codes[n])] += 1 }
        var result = [String: Int]()
        for i in numbers.indices where numbers[i] > 0 {
            result[labels[i] ?? "__unknown__", default: 0] += numbers[i]
        }
        return result
    }

    private func rank(_ q: Query, ordered: Bool = true) throws -> Ranked {
        let venues = info.editions.map { $0.venue.slug }
        let years = info.editions.map(\.year)
        func accepts<T: Equatable>(_ value: T, _ selected: [T]) -> Bool { selected.isEmpty || selected.contains(value) }
        let scope = info.editions.filter {
            accepts($0.key, q.editions) && accepts($0.venue.slug, q.venues) && accepts($0.year, q.years)
        }
        guard !scope.isEmpty, Set(q.venues).isSubset(of: venues), Set(q.years).isSubset(of: years),
              Set(q.editions).isSubset(of: info.editions.map(\.key)) else { throw CatalogError.invalid("没有对应的会议届次。") }

        let literal = q.titleCandidate
        var titles = [Int]()
        if let literal {
            let key = try index().lexicon.normalize(literal).split(whereSeparator: \.isWhitespace).joined(separator: " ")
            titles = try archive.route("title:" + key)
        }
        var exact: Int?
        if titles.isEmpty, let route = try Identifier.parse(q.q) {
            let ids = try archive.route(route.key)
            if ids.count > 1 { throw CatalogError.ambiguous(try ids.map { try record($0).id }) }
            if ids.isEmpty && !route.optional { throw CatalogError.missing }
            exact = ids.first
        }
        // An unfiltered identifier is fully resolved by the SDK route table.
        // Avoid inflating the positional index and lexicon just to display one card.
        if let exact, q == Query(q.q) {
            return Ranked(query: q, expression: Expression(), exact: true, ordinals: [exact], scope: info.records,
                          abstracts: info.editions.reduce(0) { $0 + $1.coverage.abstract },
                          unmatched: [], outsideScope: false)
        }
        try Task.checkCancellation()
        let index = try index(), c = index.facets.columns, v = index.facets.values
        let expr = try index.lexicon.parse(q, exact: exact != nil, literal: titles.isEmpty ? nil : literal)
        func codes(_ labels: [String?], _ selected: [String]) throws -> Set<UInt16>? {
            if selected.isEmpty { return nil }
            let names = labels.map { $0 ?? "__unknown__" }
            guard Set(selected).isSubset(of: names) else { throw CatalogError.invalid("目录没有此筛选项。") }
            return Set(names.indices.filter { selected.contains(names[$0]) }.map(UInt16.init))
        }
        let tracks = try codes(v.track, q.tracks), topics = try codes(v.topic, q.topics)
        let presentations = try codes(v.presentation, q.presentations)
        let allowed = Set(scope.map(\.key))
        let editions = v.edition.map { allowed.contains($0) }
        let active = v.status.map { !["withdrawn", "retracted"].contains($0) }
        let lexical = titles.count == 1 ? nil : try index.lexical(expr)
        let authors = expr.author.isEmpty ? nil : try index.author(expr.author)
        var excluded = Set<Int>()
        for atom in expr.excluded { excluded.formUnion(try index.score(atom).ids) }
        let candidates: [Int]
        if let exact { candidates = [exact] }
        else if titles.count == 1 { candidates = titles }
        else { candidates = lexical?.ids ?? authors?.ids ?? Array(0..<info.records) }
        var order = [Int]()
        for n in candidates {
            guard c.edition.indices.contains(n) else { throw CatalogError.integrity }
            if !editions[Int(c.edition[n])] || (q.with_abstract && c.abstract_words[n] == 0) ||
                (exact == nil && !q.include_inactive && !active[Int(c.status[n])]) ||
                authors?[n] == 0 || excluded.contains(n) || tracks?.contains(c.track[n]) == false ||
                topics?.contains(c.topic[n]) == false || presentations?.contains(c.presentation[n]) == false { continue }
            order.append(n)
        }
        try Task.checkCancellation()
        if ordered && q.sort == .title {
            let ranks: [UInt32] = try archive.integers("titles", count: info.records)
            order.sort { (ranks[$0], $0) < (ranks[$1], $1) }
        } else if ordered {
            let scores = q.sort == .relevance ? lexical ?? authors : nil
            let whole = q.sort == .relevance && order.count > 1 ? try index.wholeTitles(expr, candidates: order) : []
            let sign = q.sort == .oldest ? 1 : -1
            func key(_ n: Int) -> (Int, Int, Int) {
                (whole.contains(n) ? Int.min : -(scores?[n] ?? 0), sign * years[Int(c.edition[n])], n)
            }
            order.sort { key($0) < key($1) }
        }
        return Ranked(query: q, expression: expr, exact: exact != nil, ordinals: order, scope: scope.reduce(0) { $0 + $1.records },
                      abstracts: scope.reduce(0) { $0 + $1.coverage.abstract },
                      unmatched: lexical?.unmatched ?? [], outsideScope: exact != nil && order.isEmpty)
    }
}
