import Foundation
import Testing
@testable import PapersCore

@Test func modelOriginsStayCanonical() {
    #expect(CloudModel.endpoint("https://API.example.org:443/v1///") == "https://api.example.org/v1")
    for invalid in ["http://api.example.org", "https://user@api.example.org", "https://api.example.org/a?token",
                    "https://10.0.0.1", "https://host.internal", "https://dev.local", "https://api.example.org//v1",
                    "https://api.example.org/v1/chat/completions", "https://api.example.org/./v1", "https://api.example.org/v1/models"] {
        #expect(CloudModel.endpoint(invalid) == nil)
    }
}

@Test func ordersKeepCatalogTextAndRespectCloudLimits() async throws {
    let catalog = try testCatalog()
    let paper = try await catalog.paper(id: "acl-2023-short.133")
    let profile = CloudModel(id: "m" + String(repeating: "1", count: 32), model: "compatible/test", label: "Model",
                             base_url: "https://model.example.org/v1", version: 2, reasoning: false, is_default: true,
                             has_key: true, legacy_max_tokens: false, json_mode: true)
    let limits = Features.Limits(max_pdf_bytes: 96000000, max_pdf_pages: 1000, max_active_jobs: 10, requests: 10000,
                                 input_tokens: 500000, output_tokens: 500000, seconds: 3600)
    let features = Features(instance_id: "32e07b53-858d-4bd0-85e0-e07cc7066569", api_version: "1",
                            snapshot: catalog.info.snapshot, engine: nil, ready: true, pdf: true, summary: true,
                            paper_source: true, target_languages: ["zh-CN"], limits: limits)
    let budget = ModelBudget(requests: 3, input: 60000, output: 20000, seconds: 300)
    let order = try TranslationOrder(source: .text(paper), profile: profile, features: features, budget: budget, consent: true)
    #expect(order.source["abstract"] == paper.abstract)
    #expect(order.outputs == ["text"])
    let encoded = try JSONEncoder().encode(TranslationRequest(order: order, profile: profile, key: nil, keep: true, label: nil))
    let object = try #require(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
    #expect(object["key"] == nil)
    #expect(object["retain"] == nil)
    #expect((object["order"] as? [String: Any])?["pages"] == nil)
    #expect(throws: TranslationError.permission) {
        try TranslationOrder(source: .text(paper), profile: profile, features: features, budget: budget, consent: false)
    }
    #expect(throws: TranslationError.limits) {
        try TranslationOrder(source: .text(paper), profile: profile, features: features,
                             budget: ModelBudget(requests: 4, input: 2000, output: 2000, seconds: 300), consent: true)
    }
    #expect(throws: TranslationError.stale) {
        try TranslationOrder(source: .paper(paper, "different"), profile: profile, features: features, budget: budget, consent: true)
    }
    let file = Upload(origin: "aclanthology.org", label: nil, expires_at: nil, upload_id: UUID().uuidString.lowercased(),
                      sha256: "d4e9e7ebb223af1fcdb4933e9a177e62a304647576984bcba6615bd6212b2358", bytes: 269586, pages: 10)
    let upload = TranslationOrder.Source.upload(file, paper: paper.id)
    let partial = try TranslationOrder(source: upload, profile: profile, features: features, budget: budget, consent: true,
                                       pages: .pages(2, 3), translated: false)
    #expect(partial.outputs == ["bilingual"])
    #expect(partial.source["upload_id"] == file.id)
    #expect(throws: TranslationError.pages) {
        try TranslationOrder(source: upload, profile: profile, features: features, budget: budget, consent: true, pages: .pages(2, 11))
    }
    #expect(throws: TranslationError.empty) {
        try TranslationOrder(source: upload, profile: profile, features: features, budget: budget, consent: true,
                             translated: false, bilingual: false)
    }
}

@Test func summaryReceiptSurvivesRelaunchAndCannotRecreateRemovedWork() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let catalog = try testCatalog()
    let paper = try await catalog.paper(id: "acl-2023-short.133")
    let account = UUID().uuidString.lowercased()
    let op = UUID().uuidString.lowercased(), job = UUID().uuidString.lowercased()
    let receipt = Data(op.utf8)
    let store = try LibraryStore(directory: directory, owner: account)
    try await store.saveReceipt(op, bytes: receipt)
    await #expect(throws: LibraryError.invalid) { try await store.acknowledge(op, followSummary: "invalid") }
    #expect(try await store.receipts() == [receipt])
    try await store.acknowledge(op, followSummary: job)
    let resumed = try LibraryStore(directory: directory, owner: account)
    #expect(try await resumed.receipts().isEmpty)
    #expect(try await resumed.summariesToCollect() == [job])
    #expect(try await resumed.batch().edits.isEmpty)
    let other = try LibraryStore(directory: directory, owner: UUID().uuidString.lowercased())
    #expect(try await other.summariesToCollect().isEmpty)
    func record(_ key: String) -> Translation {
        Translation(key: key, paperId: paper.id, sourceHash: catalog.info.snapshot, title: paper.title,
                    abstract: paper.abstract ?? "", model: "original", created: 100, signals: [], retainedOnly: true)
    }
    let invalid = record("invalid")
    await #expect(throws: LibraryError.invalid) { try await resumed.finishSummary(job, saving: invalid) }
    #expect(try await resumed.summariesToCollect() == [job])
    let forged = record(String(repeating: "f", count: 64))
    await #expect(throws: LibraryError.invalid) { try await resumed.finishSummary(job, saving: forged) }
    let identity = [paper.id, catalog.info.snapshot, "zh-CN", "original"]
    let result = record(fingerprint(try JSONEncoder().encode(identity)))
    #expect(try await resumed.finishSummary(job, saving: result))
    #expect(try await resumed.summariesToCollect().isEmpty)
    #expect(try await resumed.batch().edits.map(\.value) == [.translation(result)])
    try await resumed.remove(.translation(result))
    try await resumed.acknowledge(op, followSummary: job)
    #expect(try await resumed.finishSummary(job, saving: result) == false)
    #expect(try await resumed.snapshot().translations.isEmpty)
}

@Test func privateTransfersAreBoundToAccountAndUploadReservation() throws {
    let owner = UUID().uuidString.lowercased(), id = UUID().uuidString.lowercased()
    let directory = "papers/\(owner)/uploads/\(id).pdf"
    let query = "vercel-blob-delegation=a&vercel-blob-signature=b"
    let receive = "https://store.private.blob.vercel-storage.com/\(directory)?\(query)"
    let send = "https://vercel.com/api/blob/?pathname=" + directory.replacingOccurrences(of: "/", with: "%2F") + "&" + query
    #expect(PDFGrant.download(receive, owner: owner, kind: .original, id: id)?.absoluteString == receive)
    #expect(PDFGrant.upload(send, owner: owner, reservation: id)?.absoluteString == send)
    #expect(PDFGrant.upload(send, owner: owner, reservation: UUID().uuidString) == nil)
    #expect(PDFGrant.upload(send + "&pathname=other", owner: owner, reservation: id) == nil)
    #expect(PDFGrant.download(receive, owner: UUID().uuidString.lowercased(), kind: .original, id: id) == nil)
    #expect(PDFGrant.download(receive, owner: owner, kind: .original, id: nil) == nil)
    let attempt = UUID().uuidString.lowercased()
    let job = "papers/\(owner)/\(id)/\(attempt)/"
    let edition = receive.replacingOccurrences(of: directory, with: job + "monolingual.pdf")
    #expect(PDFGrant.download(edition, owner: owner, kind: .monolingual, id: id)?.absoluteString == edition)
    #expect(PDFGrant.download(edition, owner: owner, kind: .bilingual, id: id) == nil)
    #expect(PDFGrant.download(edition, owner: owner, kind: .monolingual, id: attempt) == nil)
    let original = receive.replacingOccurrences(of: directory, with: job + "original.pdf")
    #expect(PDFGrant.download(original, owner: owner, kind: .original, id: nil)?.absoluteString == original)
    for (a, b) in [("https:", "http:"), (".private.", ".public."), (".com/", ".com.example/"),
                   ("uploads/", "../"), ("uploads/", "%2e%2e/"), (query, "key="), (".pdf", ".json")] {
        #expect(PDFGrant.download(receive.replacingOccurrences(of: a, with: b), owner: owner, kind: .original, id: id) == nil)
    }
}

// Services reports structural checks independently of meaning. A page selection is
// relative to the file that was generated, while actions in the reader use source pages.
@Test func reviewUsesSourcePageNumbersAndNeverInflatesCoverage() throws {
    let report = try JSONDecoder().decode(TranslationJob.Quality.self, from: Data(#"""
        {"level":"review","semantic_review":"not_performed",
         "coverage":{"checked_pages":1,"required":14,"retained":1,"source_pages":1,"verified":11},
         "page_mapping":[{"output_page":1,"source_page":3}],
         "reasons":[{"code":"possible_untranslated","output_pages":[1],"source_pages":[]},
                    {"code":"pdf_links_not_fully_preserved","source_pages":[3]}]}
        """#.utf8))
    try report.checkCoverage()
    #expect(report.reasons.map(report.pages(for:)) == [[3], [3]])
    #expect(report.coverage?.verified == 11)
    #expect(report.coverage?.retained == 1)
    let invalid = try JSONDecoder().decode(TranslationJob.Quality.self, from: Data(#"""
        {"level":"checked","semantic_review":"not_performed","page_mapping":[],"reasons":[],
         "coverage":{"required":1,"verified":2}}
        """#.utf8))
    #expect(throws: TranslationError.quality) { try invalid.checkCoverage() }
}

@Test func checkedReportsCannotContradictTheirOwnPageCount() throws {
    func validate(_ coverage: String, level: String = "checked") throws {
        let json = """
        {"level":"\(level)","semantic_review":"not_performed","coverage":\(coverage),
         "page_mapping":[{"output_page":1,"source_page":17}],"reasons":[]}
        """
        let report = try JSONDecoder().decode(TranslationJob.Quality.self, from: Data(json.utf8))
        try report.check(summary: false, start: 17, end: 17)
    }
    try validate("null")
    try validate(#"{"checked_pages":1,"source_pages":1}"#)
    let partial = #"{"required":9,"verified":9,"retained":13,"checked_pages":0,"source_pages":1}"#
    try validate(partial, level: "review")
    #expect(throws: TranslationError.quality) { try validate(partial) }
    #expect(throws: TranslationError.quality) { try validate(#"{"checked_pages":0}"#) }
}

@Test func reviewCanListASubsetOfTermsWithoutInflatingMatches() throws {
    let text = #"""
        {"level":"review","semantic_review":"not_performed","page_mapping":[{"source_page":7,"output_page":1}],
         "reasons":[{"code":"terminology_inconsistent","output_pages":[1],"terminology_term_count":3,
           "terminology_terms":[{"src":"kernel","tgt":"核函数","source_rows":4,"rendered_rows":1}]}]}
        """#
    func verify(_ data: String) throws {
        let report = try JSONDecoder().decode(TranslationJob.Quality.self, from: Data(data.utf8))
        try report.check(summary: false, start: 7, end: 7)
    }
    try verify(text)
    for (from, to) in [(#""level":"review""#, #""level":"checked""#),
                       (#""terminology_term_count":3"#, #""terminology_term_count":0"#),
                       (#""source_rows":4"#, #""source_rows":0"#), (#""rendered_rows":1"#, #""rendered_rows":5"#)] {
        #expect(throws: TranslationError.quality) { try verify(text.replacingOccurrences(of: from, with: to)) }
    }
}

@Test func expiredReportsOpenOnlyTheMatchingLocalEdition() throws {
    let task = UUID().uuidString.lowercased()
    let paper = "acl-2023-short.133"
    let source = String(repeating: "b", count: 64)
    func job(_ state: String, match: String = "verified") throws -> TranslationJob {
        let json = #"""
        {"id":"\#(task)","provider_id":"cloud","model":"test","kind":"pdf","target_language":"zh-CN",
         "status":"succeeded","artifact_state":"\#(state)","source_sha256":"\#(source)",
         "source":{"type":"paper","paper_id":"\#(paper)"},"source_pages":12,"source_match":"\#(match)",
         "outputs":["bilingual","monolingual"],"available_outputs":\#(state == "available" ? #"["bilingual","monolingual"]"# : "[]"),
         "pages":{"first":4,"last":5},"progress":{"percent":100},
         "usage":{"model_requests":1,"unreported_requests":0},"usage_state":"known",
         "limits":{"requests":5,"input_tokens":2000,"output_tokens":2000,"seconds":60},
         "created_at":"2026-12-30","updated_at":"2026-12-31",
         "quality":{"level":"review","semantic_review":"not_performed",
                    "reasons":[{"code":"pdf_math_symbols","source_pages":[5]}],
                    "page_mapping":[{"output_page":1,"source_page":4},{"output_page":2,"source_page":5}]}}
        """#
        return try JSONDecoder().decode(TranslationJob.self, from: Data(json.utf8)).checked()
    }
    func copy(_ kind: PDFKind, _ letter: String = "a", first: Int = 4, pages: Int = 2,
              owner: String? = nil, fingerprint: String? = nil, article: String? = nil) -> PDFFile {
        let origin = PDFFile.Origin(title: "A", paper: article ?? paper, kind: kind, task: owner ?? task,
                                    hash: fingerprint ?? source, first: first, last: first + pages - 1)
        return PDFFile(origin: origin, digest: String(repeating: letter, count: 64), pages: pages, bytes: 740, added: .now)
    }
    let expired = try job("expired")
    let cloud = try job("available")
    #expect(throws: TranslationError.self) { try job("available", match: "unrecognized") }
    let original = PDFFile(origin: .init(title: "A", paper: paper), digest: source, pages: 12, bytes: 720, added: .now)
    let local = copy(.monolingual)
    let other = copy(.bilingual, "c")
    let choices = expired.pdfEditions(in: [original, local])
    #expect(choices.kinds == [.original, .monolingual])
    #expect(choices.review(preferred: .bilingual) == .monolingual)
    #expect(choices.local[.monolingual] == local)
    #expect(expired.pdfEditions(in: [original]).review(preferred: nil) == nil)
    #expect(expired.pdfEditions(in: [local], excluding: [local.digest]).kinds.isEmpty)
    #expect(cloud.pdfEditions(in: [local]).review(preferred: nil) == .monolingual)
    #expect(cloud.pdfEditions(in: [local]).review(preferred: .bilingual) == .bilingual)
    #expect(expired.pdfEditions(in: [local, other]).review(preferred: nil) == .bilingual)
    #expect(expired.pdfEditions(in: [local, copy(.monolingual, "d")]).kinds.isEmpty)
    let unrelated = [copy(.bilingual, first: 3), copy(.monolingual, pages: 3),
                     copy(.monolingual, owner: UUID().uuidString), copy(.bilingual, article: "acl-2023-short.44"),
                     copy(.bilingual, fingerprint: String(repeating: "d", count: 64))]
    #expect(expired.pdfEditions(in: unrelated).kinds.isEmpty)
    let unconfirmed = try job("expired", match: "unconfirmed")
    #expect(unconfirmed.paper == nil)
    #expect(unconfirmed.source.paper_id == paper)
    #expect(unconfirmed.pdfEditions(in: [original, local, other]).kinds.isEmpty)
    let standalone = PDFFile(origin: .init(title: "Separate PDF", kind: .monolingual, task: task,
                                           hash: source, first: 4, last: 5),
                             digest: local.digest, pages: 2, bytes: local.bytes, added: .now)
    #expect(unconfirmed.matchesPDF(standalone))
    #expect(unconfirmed.pdfEditions(in: [local, standalone]).local[.monolingual] == standalone)
}
