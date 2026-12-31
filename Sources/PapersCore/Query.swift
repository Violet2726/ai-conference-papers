import Foundation

public struct Query: Codable, Hashable, Sendable {
    public enum Sort: String, Codable, CaseIterable, Sendable {
        case relevance, year, oldest, title
    }
    public var q = "", author = ""
    public var editions = [String](), venues = [String](), years = [Int]()
    public var topics = [String](), tracks = [String](), presentations = [String]()
    public var sort = Sort.relevance
    public var expand = false, explore = false, include_inactive = false, with_abstract = false

    public init(_ q: String = "") { self.q = q }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        func get<T: Decodable>(_ key: CodingKeys, _ value: T) throws -> T {
            try c.decodeIfPresent(T.self, forKey: key) ?? value
        }
        q = try get(.q, "")
        author = try get(.author, "")
        editions = try get(.editions, [])
        venues = try get(.venues, [])
        years = try get(.years, [])
        topics = try get(.topics, [])
        tracks = try get(.tracks, [])
        presentations = try get(.presentations, [])
        sort = try get(.sort, .relevance)
        expand = try get(.expand, false)
        explore = try get(.explore, false)
        include_inactive = try get(.include_inactive, false)
        with_abstract = try get(.with_abstract, false)
    }

    func normalized() throws -> Query {
        guard q.unicodeScalars.count <= 512, author.unicodeScalars.count <= 160,
              !(q + author).matches(#"[\x00-\x08\x0B\x0C\x0E-\x1F]"#) else {
            throw CatalogError.invalid("查询最多 512 字符，作者最多 160 字符，请检查是否含有控制字符。")
        }
        let invalid = CatalogError.invalid("请检查筛选值和年份，每一项最多可选 128 个值。")
        func values(_ raw: [String], slug: Bool = false) throws -> [String] {
            guard raw.count <= 128 else { throw invalid }
            var ready = [String]()
            for item in raw {
                let value = slug ? item.slug : item
                guard !value.isEmpty, item.unicodeScalars.count <= 512,
                      !item.matches(#"[\x00-\x1f]"#) else { throw invalid }
                ready.append(value)
            }
            ready.sort { $0.utf8.lexicographicallyPrecedes($1.utf8) }
            var unique = [String]()
            for value in ready where unique.last?.utf8.elementsEqual(value.utf8) != true { unique.append(value) }
            return unique
        }
        guard years.count <= 128, years.allSatisfy({ (1900...2200).contains($0) }) else { throw invalid }
        var result = self
        result.q = q.trimmed
        result.author = author.trimmed
        result.venues = try values(venues, slug: true)
        result.editions = try values(editions, slug: true)
        result.years = Set(years).sorted()
        result.tracks = try values(tracks)
        result.topics = try values(topics)
        result.presentations = try values(presentations)
        return result
    }

    var titleCandidate: String? {
        guard !q.isEmpty, !explore else { return nil }
        if let literal = q.groups(#"^title:"([^"]+)"$"#) { return literal[1] }
        guard q.contains(where: \.isWhitespace), !q.matches(#"(?:^|\s)-?(?:title|abstract|topic|author):"#) else { return nil }
        return q.split(whereSeparator: \.isWhitespace).count > 24 ||
            q.matches(#"[:()"*]|(?:^|\s)(?:-|(?:OR|[^\w\s]+)(?:\s|$))"#) ? q : nil
    }
}

extension String {
    var trimmed: String {
        replacingOccurrences(of: "\u{FEFF}", with: " ").replacingOccurrences(of: "\u{85}", with: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }
    var slug: String { lowercased().replacingOccurrences(of: " ", with: "") }

    func matches(_ pattern: String) -> Bool {
        range(of: pattern, options: .regularExpression) != nil
    }

    func groups(_ pattern: String) -> [String]? {
        guard let match = try? NSRegularExpression(pattern: pattern).firstMatch(in: self, range: NSRange(startIndex..., in: self)) else { return nil }
        let ns = self as NSString
        return (0..<match.numberOfRanges).map { i in
            let r = match.range(at: i)
            return r.location == NSNotFound ? "" : ns.substring(with: r)
        }
    }
}

struct Atom: Hashable {
    let terms: [String]
    var fields = 15
    var prefix = false
    var alias = [String]()
    var inflection: String?
}

struct Expression {
    var groups = [[Atom]()]
    var excluded = [Atom]()
    var author = [String]()
    var sequence = [String]()
    var support = [Atom: [Atom]]()
    var exploring: Bool { !sequence.isEmpty }

    func phrases(_ group: [Atom]) -> [(Atom, Int)] {
        let atoms: [Atom?] = exploring
            ? sequence.map { word in group.first { $0.terms[0] == word } }
            : group.map(Optional.some)
        guard atoms.count >= 2 else { return [] }
        var seen = Set<[Atom]>()
        var result = [(Atom, Int)]()
        for (left, right) in zip(atoms, atoms.dropFirst()) {
            guard let left, let right, !left.prefix, !right.prefix,
                  left.terms.count == 1, right.terms.count == 1, seen.insert([left, right]).inserted else { continue }
            let fields = left.fields & right.fields & 3
            if fields != 0 { result.append((Atom(terms: left.terms + right.terms, fields: fields), 1)) }
        }
        var full = Atom(terms: [], fields: 3)
        var words = [String]()
        for item in atoms {
            guard let item, !item.prefix else { return result }
            full.fields &= item.fields
            words += item.terms
        }
        if full.fields != 0 { result.append((Atom(terms: words, fields: full.fields), 2)) }
        return result
    }
}

struct Lexicon: Decodable {
    let exceptions, forms, greek, inflections: [String: String]
    let aliases, related, author_spellings: [String: [String]]
    let stop: Set<String>

    // Use scalar boundaries and the snapshot's full case-fold exceptions, including scientific symbols.
    func normalize(_ value: String) -> String {
        let s = value.precomposedStringWithCompatibilityMapping
        if s.utf8.allSatisfy({ $0 < 128 }) { return s.lowercased() }
        return s.unicodeScalars.map { exceptions[String($0)] ?? String($0).lowercased() }.joined()
    }

    static let token = try! NSRegularExpression(
        pattern: #"[\p{L}\p{Nl}\p{No}]\*(?![\p{L}\p{N}])|[\p{L}\p{N}][\p{L}\p{N}\u0300-\u036f]*(?:(?:\+\+|#)(?![\p{L}\p{N}]))?"#)
    private static let lexeme = try! NSRegularExpression(
        pattern: #"(-?)(?:([A-Za-z]+):)?(?:"([^"]*)"|([^\s"]+))(?=$|\s)"#)

    func words(_ value: String) -> [String] {
        let s = normalize(value) as NSString
        return Self.token.matches(in: s as String, range: NSRange(location: 0, length: s.length)).map {
            let w = s.substring(with: $0.range)
            return greek[w] ?? forms[w] ?? w
        }
    }

    func parse(_ query: Query, exact: Bool, literal: String?) throws -> Expression {
        var expr = Expression()
        var unique = Set<String>()
        expr.author = words(query.author).filter { unique.insert($0).inserted }
        guard query.author.isEmpty || (1...24).contains(expr.author.count) else { throw CatalogError.invalid("请输入有效的作者姓名。") }
        if let literal {
            expr.groups = [[Atom(terms: words(literal), fields: 1)]]
            return expr
        }
        if exact || query.q.isEmpty { return expr }
        if query.explore {
            expr.sequence = words(query.q)
            unique.removeAll()
            let terms = expr.sequence.filter { !stop.contains($0) && unique.insert($0).inserted }
            guard (1...48).contains(terms.count) else { throw CatalogError.invalid("请输入 1 至 48 个有效的研究关键词。") }
            expr.groups[0] = terms.map { word in
                let other = inflections[word]
                let alias = query.expand ? aliases[word] ?? aliases[other ?? ""] ?? [] : []
                return Atom(terms: [word], fields: 7, alias: alias, inflection: other)
            }
            if terms.count > 1 {
                for atom in expr.groups[0] {
                    expr.support[atom] = related[atom.terms[0]]?.map {
                        Atom(terms: [$0], fields: 7, inflection: inflections[$0])
                    }
                }
            }
            return expr
        }
        let input = query.q as NSString
        var cursor = 0, count = 0
        let syntax = CatalogError.invalid("请检查引号、字段名或 OR 的位置。短语请用英文双引号。")
        while cursor < input.length {
            let remaining = NSRange(location: cursor, length: input.length - cursor)
            let start = input.rangeOfCharacter(from: .whitespacesAndNewlines.inverted, options: [], range: remaining).location
            if start == NSNotFound { break }
            guard let m = Self.lexeme.firstMatch(in: query.q, options: .anchored,
                                range: NSRange(location: start, length: input.length - start)) else { throw syntax }
            cursor = NSMaxRange(m.range)
            func part(_ i: Int) -> String { m.range(at: i).location == NSNotFound ? "" : input.substring(with: m.range(at: i)) }
            if part(0) == "OR" {
                guard !expr.groups.last!.isEmpty, expr.groups.count < 8 else { throw syntax }
                expr.groups.append([])
                continue
            }
            let neg = !part(1).isEmpty, label = part(2), quoted = m.range(at: 3).location != NSNotFound
            let field = ["title", "abstract", "topic", "author"].firstIndex(of: label)
            let text = quoted ? part(3) : part(4)
            guard label.isEmpty || field != nil, quoted || !text.contains(where: { "():".contains($0) }) else { throw syntax }
            let terms = words(text)
            let stars = text.filter { $0 == "*" }.count
            let prefix = !quoted && stars > terms.filter { $0.hasSuffix("*") }.count
            guard !terms.isEmpty else { throw syntax }
            if prefix && (stars != 1 || !text.hasSuffix("*") || terms.count != 1 || terms[0].unicodeScalars.count < 3) {
                throw CatalogError.invalid("前缀至少需要三个字符，星号只能放在词尾。")
            }
            count += 1
            guard count <= 24 else { throw CatalogError.invalid("严格检索最多使用 24 个条件。") }
            let expand = query.expand && terms.count == 1 && !neg && !prefix && !quoted && field != 3
            let atom = Atom(terms: terms, fields: field.map { 1 << $0 } ?? 15,
                            prefix: prefix, alias: expand ? aliases[terms[0]] ?? [] : [])
            if neg { expr.excluded.append(atom) } else { expr.groups[expr.groups.count - 1].append(atom) }
        }
        if expr.groups.count > 1 && expr.groups.last!.isEmpty { throw syntax }
        if !expr.excluded.isEmpty && expr.groups[0].isEmpty && query.venues.isEmpty && query.years.isEmpty && query.editions.isEmpty {
            throw CatalogError.invalid("仅排除词时，请指定会议或年份。")
        }
        return expr
    }
}
