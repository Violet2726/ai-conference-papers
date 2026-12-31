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
    let catalog = try Catalog(url: bundled)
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
    let catalog = try Catalog(url: bundled)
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
    #expect(PDFGrant.download(receive, owner: owner)?.absoluteString == receive)
    #expect(PDFGrant.upload(send, owner: owner, reservation: id)?.absoluteString == send)
    #expect(PDFGrant.upload(send, owner: owner, reservation: UUID().uuidString) == nil)
    #expect(PDFGrant.upload(send + "&pathname=other", owner: owner, reservation: id) == nil)
    #expect(PDFGrant.download(receive, owner: UUID().uuidString) == nil)
    for (a, b) in [("https:", "http:"), (".private.", ".public."), (".com/", ".com.example/"),
                   ("uploads/", "../"), ("uploads/", "%2e%2e/"), (query, "key="), (".pdf", ".json")] {
        #expect(PDFGrant.download(receive.replacingOccurrences(of: a, with: b), owner: owner) == nil)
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
