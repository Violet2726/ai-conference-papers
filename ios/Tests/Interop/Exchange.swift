import Foundation

/// Each invocation starts a new Swift process. The server sees only the real public wire format.
@main struct Exchange {
    struct Config: Decodable {
        let owner: String
        let model: CloudModel
        let features: Features
        let queryID, translationID, sourceHash: String?
    }
    static func main() async throws {
        let directory = URL(fileURLWithPath: CommandLine.arguments[1])
        if CommandLine.arguments[2] == "math" {
            do { return try testMath() }
            catch { exit(EXIT_FAILURE) }
        }
        if CommandLine.arguments[2] == "website" {
            do { return try await testPublication(directory, site: CommandLine.arguments[3]) }
            catch {
                print("Catalog verification failed (\(error)).")
                exit(EXIT_FAILURE)
            }
        }
        func read<T: Decodable>(_ file: String) throws -> T {
            try JSONDecoder().decode(T.self, from: Data(contentsOf: directory.appending(path: file)))
        }
        func write<T: Encodable>(_ value: T, _ file: String) throws {
            try JSONEncoder().encode(value).write(to: directory.appending(path: file), options: .atomic)
        }
        let config: Config = try read("config")
        let library = try LibraryStore(directory: directory, owner: config.owner)
        let source = URL(fileURLWithPath: "../paperdata/release")
        let cache = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: cache) }
        let manifest = try CatalogManifest(Data(contentsOf: source.appending(path: "manifest.json")))
        let db = try Catalog(directory: cache, manifest: manifest, transport: CatalogTransport(site: false) { path, _, _, _ in
            try Data(contentsOf: source.appending(path: path.split(separator: "/").dropFirst(2).joined(separator: "/")))
        })
        let paper = try await db.paper(id: "acl-2023-short.133")
        var query = Query("  \"retrieval\" OR TableQA  ")
        query.years = [2025, 2023]
        query.venues = ["ACL", "AA AI"]
        query.author = " Lin "
        query.expand = true
        let pin = db.info.snapshot
        let step = CommandLine.arguments[2]
        if step == "prepare" {
            let user: Account = try read("account")
            guard user.id == config.owner, user.name == "跨端 Interop", user.preferences.retain != true,
                  config.model.is_default, !config.model.has_key, config.model.valid else { throw LibraryError.invalid }
            try write(user.changingRetention(to: true), "native-retain")
            try write(["name": "  文献笔记 "], "native-profile")
            let profile = ModelProfile(id: "m" + UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased(),
                                       model: "example/multilingual", baseURL: "https://api.example.org/v1",
                                       reasoning: false, legacy: true, json: false)
            try write(profile.save(label: "iOS", version: 0, store: false, preferred: true, key: "not-to-be-sent"), "add-model")
            var offset = 0
            let sample = db.info.editions.map { edition in
                defer { offset += edition.records }
                return offset + edition.records / 2
            }
            var records = try await db.records(sample, detail: true)
            for id in ["neurips-2026-kLdvyyeVCk", "iclr-2024-pszewhybU9", "iclr-2023-1_jtWjhSSkr",
                       "kdd-2023-3580305.3599331", paper.id] {
                records.append(try await db.paper(id: id))
            }
            try write(records, "references")
            try write(records.map(\.citationLink), "links")
            for format in CitationFormat.allCases {
                let content = try await format.bibliography(records.map(\.id), in: db)
                try content.write(to: directory.appending(path: "refs." + format.fileExtension))
            }
            let input = try Data(contentsOf: directory.appending(path: "web-review"))
            let review = try await db.review(Review.read(input))
            guard let selection = review.document.ids, review.matched == selection,
                  try await db.selection(in: review).items.map(\.id) == selection else { throw Review.Problem.selection }
            try await db.exportReview(review.document.query, ids: selection).write(to: directory.appending(path: "swift-review"))
            let shared = try SearchLink.url(for: query, snapshot: pin)
            let parsed = try SearchLink(shared.absoluteString)
            guard try parsed.query == query.libraryQuery() else { throw Review.Problem.link }
            try write(shared.absoluteString, "search-link")
            try query.identityBytes(snapshot: pin).write(to: directory.appending(path: "identity"))
            try paper.summarySourceBytes().write(to: directory.appending(path: "digest"))
            let budget = ModelBudget(requests: 3, input: 4096, output: 4096, seconds: 300)
            try write(TranslationOrder(source: .text(paper), profile: config.model, features: config.features,
                                       budget: budget, consent: true), "text")
            try write(TranslationOrder(source: .paper(paper, pin), profile: config.model, features: config.features,
                                       budget: budget, consent: true, pages: .pages(2, 4)), "pdf")
            do {
                let result: TranslationJob = try read("completed-pdf")
                let offset: TranslationJob = try read("offset-pdf")
                guard let quality = try result.checked().quality, let counts = quality.coverage,
                      result.readable, !result.summary, result.paper == nil,
                      let located = try offset.checked().quality,
                      let end = result.end, quality.page_mapping.count == end - result.start + 1 else {
                    throw TranslationError.invalid
                }
                try write(located.reasons.map(located.pages(for:)), "review-pages")
                try write([counts.required, counts.verified, counts.retained, counts.source_pages, counts.checked_pages],
                          "review-counts")
                for name in ["damaged-mapping", "damaged-counts"] {
                    let damaged: TranslationJob = try read(name)
                    do {
                        _ = try damaged.checked()
                        throw TranslationError.invalid
                    } catch TranslationError.quality { }
                }
            }
            let completed: TranslationJob = try read("completed")
            guard let id = try completed.checked().paper else { throw TranslationError.source }
            let original = try await db.paper(id: id)
            try original.summarySourceBytes().write(to: directory.appending(path: "summary-input"))
            try completed.translationKeyBytes().write(to: directory.appending(path: "translation-identity"))
            return
        }
        if step == "models" {
            let models: [CloudModel] = try read("models")
            guard models.count == 2, models.allSatisfy(\.valid), let added = models.first, added.is_default,
                  added.model == "example/multilingual", added.json_mode == false, added.legacy_max_tokens == true,
                  added.version == 1, !added.has_key, models.last?.id == config.model.id else { throw LibraryError.invalid }
            try write(config.model.request(.preferred), "default-model")
            try write(added.request(.clear), "clear-model")
            try write(added.request(.delete), "delete-model")
            return
        }
        if step == "restore" {
            let part = try Data(contentsOf: directory.appending(path: "from-web"))
            let backup = try LibraryBackup.read(part)
            let fresh = try LibraryStore(directory: directory)
            guard try await fresh.importMissing(backup) == backup.count,
                  try await fresh.importMissing(backup) == 0 else { throw LibraryError.invalid }
            let restored = try await fresh.snapshot()
            let source = try await library.snapshot()
            guard restored.entries == source.entries, restored.translations == source.translations,
                  restored.queries == source.queries, restored.pending == 0 else { throw LibraryError.invalid }
            return
        }
        if step == "save" {
            let user: Account = try read("account")
            guard user.name == "文献笔记", user.preferences.retain == true,
                  user.preference_revision > 0 else { throw LibraryError.invalid }
            let reply: TranslationJob = try read("job")
            _ = try reply.checked()
            let completed: TranslationJob = try read("completed")
            let text: TextArtifact = try read("artifact")
            guard let key = config.translationID, let hash = config.sourceHash,
                  let sourceID = completed.paper else { throw TranslationError.source }
            let original = try await db.paper(id: sourceID)
            try await library.saveTranslation(text.libraryRecord(for: original, job: completed, sourceHash: hash, key: key, created: 500))
            let id = config.queryID!
            try await library.remember(query: query, id: id, snapshot: pin, at: 400, pinned: true)
            try await library.change(card: paper, snapshot: pin) {
                $0.searchId = id
                $0.opened = 512
                $0.saved = 500
                $0.note = "核对表格的检索与生成阶段 · 3 A\u{030A}"
                $0.modified = 500
                $0.version = 1
                $0.tags = ["TableQA", "检索"]
                $0.position = .init(snapshot: pin, section: ".abstract-block", ratio: 0.12, at: 511)
                $0.pdfPosition = PDFPosition(sha256: "d4e9e7ebb223af1fcdb4933e9a177e62a304647576984bcba6615bd6212b2358",
                                             page: 2, at: 512, copy: .init(
                                                id: reply.id, kind: "bilingual", point: PDFPoint(x: 1.04e-6, y: 1e-8)))
            }
        } else {
            try await library.apply(read("reply"), sent: read("batch"), owner: config.owner)
            let state = try await library.snapshot()
            guard let entry = state.entries[paper.id], state.queries.first?.pinned == true,
                  entry.position?.ratio == 0.12, let progress = entry.pdfPosition,
                  progress.match(progress.sha256)?.page == 2 else { throw LibraryError.invalid }
            if let id = config.translationID, state.translations.first?.id != id { throw LibraryError.invalid }
            switch step {
            case "edit":
                guard state.pending == 0 else { throw LibraryError.invalid }
                try await library.change(card: paper, snapshot: pin) {
                    $0.note += " · iPhone"
                    $0.modified = 800
                    $0.version += 1
                    $0.tags?.append("离线")
                    $0.tags?.append("A\u{030A}")
                    $0.pdfPosition = progress.merged(with: .init(sha256: progress.sha256, page: 4, at: 770, first: 3, last: 5))
                }
            case "merge":
                guard let disagreement = state.conflicts.first, state.conflicts.count == 1,
                      entry.note.hasSuffix("Web"), entry.read, entry.tags?.contains("离线") == true,
                      entry.tags?.contains("网页") == true else { throw LibraryError.invalid }
                guard progress.page == 7, progress.others?.map(\.page) == [4, 2] else { throw LibraryError.invalid }
                try write(entry, "merged")
                try await library.resolve(disagreement, choosing: .useLocal)
            case "done":
                guard state.pending == 0, state.conflicts.isEmpty, entry.note.hasSuffix("iPhone"), entry.read,
                      entry.tags?.count == 6, entry.tags?.contains("A\u{030A}") == true,
                      entry.tags?.contains("\u{00C5}") == true else { throw LibraryError.invalid }
                try LibraryBackup.export(state) { data in
                    try data.write(to: directory.appending(path: "from-iphone"), options: .atomic)
                }
            default: throw LibraryError.invalid
            }
        }
        try await write(library.batch(), "batch")
    }
}
