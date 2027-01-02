import Foundation

public struct TranslationJob: Decodable, Identifiable, Sendable {
    public enum Status: String, Codable, Sendable { case queued, running, succeeded, failed, cancelling, cancelled }
    public enum Artifact: String, Codable, Sendable { case none, available, expired, deleted, unavailable }
    public struct Source: Decodable, Sendable {
        public let type: String
        public let paper_id, reader_paper_id, upload_id, snapshot, arxiv_id, origin: String?
    }
    public struct Progress: Decodable, Sendable {
        public let stage: String?
        public let percent: Double
        public let page, page_count, part_first, part_last, blocks_done, blocks_total: Int?
    }
    public struct Usage: Decodable, Sendable {
        public struct Metrics: Decodable, Sendable {
            public let seconds: [String: Double]
            public let completed: [String: Int]
        }
        public let model_requests, unreported_requests: Int
        public let total_tokens, prompt_tokens, completion_tokens, retries, reused: Int?
        public let estimated_cost_usd: Double?
        public let metrics: Metrics?
    }
    public struct Quality: Codable, Hashable, Sendable {
        public struct Coverage: Codable, Hashable, Sendable {
            public let required, verified, retained, source_pages, checked_pages: Int?
        }
        public struct Mapping: Codable, Hashable, Sendable {
            public let output_page, source_page: Int
        }
        public enum Level: String, Codable, Hashable, Sendable { case checked, review, retained_only }
        public struct Reason: Codable, Hashable, Sendable {
            public struct Term: Codable, Hashable, Sendable {
                public let src, tgt: String
                public let source_rows, rendered_rows: Int
            }
            public let code: String
            public let fields: [String]?
            public let source_pages, output_pages: [Int]?
            public let terminology_terms: [Term]?
            public let unverified_source_char_share: Double?
            public let terminology_term_count, unverified_block_count: Int?
        }
        public let coverage: Coverage?
        public let level: Level
        public let reasons: [Reason]
        public let semantic_review: String
        public let page_mapping: [Mapping]

        /// A reason can name output pages only. Resolve those through the service's verified mapping.
        public func pages(for reason: Reason) -> [Int] {
            if let original = reason.source_pages, !original.isEmpty { return original }
            return (reason.output_pages ?? []).compactMap { output in
                guard output > 0, output <= page_mapping.count else { return nil }
                return page_mapping[output - 1].source_page
            }
        }

        /// A downloaded edition retains page evidence, never the task,
        /// terminology text or other arbitrary fields from the response.
        public var offline: Self? {
            guard !page_mapping.isEmpty else { return nil }
            let signals = reasons.map { item in
                Reason(code: item.code.matches("^[a-z][a-z_0-9]{0,63}$") ? item.code : "unknown",
                       fields: nil, source_pages: pages(for: item), output_pages: nil, terminology_terms: nil,
                       unverified_source_char_share: item.unverified_source_char_share,
                       terminology_term_count: item.terminology_term_count,
                       unverified_block_count: item.unverified_block_count)
            }
            return Self(coverage: coverage, level: level, reasons: signals, semantic_review: semantic_review,
                        page_mapping: page_mapping)
        }

        func check(summary: Bool, start: Int, end: Int?) throws {
            guard semantic_review == "not_performed", level != .checked || reasons.isEmpty
            else { throw TranslationError.quality }
            try checkCoverage()
            let map = page_mapping
            if !map.isEmpty {
                guard !summary, end == nil || end == map.last?.source_page else { throw TranslationError.quality }
                for (i, row) in map.enumerated() {
                    guard row.output_page == i + 1 && row.source_page == start + i else { throw TranslationError.quality }
                }
            }
            for signal in reasons {
                let original = signal.source_pages ?? [], output = signal.output_pages ?? []
                let terms = signal.terminology_terms ?? []
                guard !signal.code.isEmpty,
                      original == Array(Set(original)).sorted(), output == Array(Set(output)).sorted(),
                      original.allSatisfy({ $0 >= start && $0 < start + map.count }),
                      output.allSatisfy({ $0 >= 1 && $0 <= map.count }),
                      original.isEmpty || output.isEmpty || output.map({ map[$0 - 1].source_page }) == original,
                      (0...1).contains(signal.unverified_source_char_share ?? 0),
                      (signal.unverified_block_count ?? 0) >= 0,
                      (signal.terminology_term_count ?? terms.count) >= terms.count,
                      terms.allSatisfy({ !$0.src.isEmpty && !$0.tgt.isEmpty && $0.source_rows > 0 &&
                          $0.rendered_rows >= 0 && $0.rendered_rows <= $0.source_rows })
                else { throw TranslationError.quality }
            }
        }

        func checkCoverage() throws {
            guard let counts = coverage else { return }
            let values = [counts.required, counts.verified, counts.retained, counts.source_pages, counts.checked_pages]
            guard values.compactMap({ $0 }).allSatisfy({ $0 >= 0 }),
                  counts.source_pages == nil || counts.source_pages == page_mapping.count else { throw TranslationError.quality }
            if let checked = counts.checked_pages {
                guard checked <= page_mapping.count, level != .checked || checked == page_mapping.count
                else { throw TranslationError.quality }
            }
            if let required = counts.required, let verified = counts.verified {
                guard verified <= required, level != .checked || verified == required else { throw TranslationError.quality }
            }
        }
    }
    public struct Failure: Decodable, Sendable {
        public let code: String
        public let stage: String?
        public let attempts, http_status: Int?
    }

    public let id, kind, provider_id, model, target_language, source_sha256: String
    public let status: Status
    public let artifact_state: Artifact
    public let source: Source
    public let source_pages, profile_version, segments, saved_responses: Int?
    public let temporary_key, retain: Bool?
    public let pages: PageSelection?
    public let progress: Progress
    public let usage: Usage
    public let usage_state, created_at, updated_at: String
    public let published_at, expires_at, engine, source_version, source_origin, source_match: String?
    public let repair_from, resumed_from, file_label, preprint_id: String?
    public let limits: ModelBudget
    public let error: Failure?
    public let quality: Quality?
    public let outputs, available_outputs: [String]

    public var active: Bool { [.queued, .running, .cancelling].contains(status) }
    /// The request retains the submitted ID even when the file cannot be linked.
    public var paper: String? {
        guard source_match != "unconfirmed",
              let id = source.type == "paper" ? source.paper_id : source.reader_paper_id,
              isPaperID(id) else { return nil }
        return id
    }
    public var summary: Bool { kind == "summary" }
    public var readable: Bool { status == .succeeded && artifact_state == .available }
    public var start: Int { if case .pages(let first, _) = pages { return first }; return 1 }
    public var end: Int? { if case .pages(_, let last) = pages { return last }; return source_pages }
    public var partial: Bool { repair_from != nil || start != 1 || end != source_pages }
    public var displayModel: String {
        (provider_id.matches("^m[a-f0-9]{32}$") ? "BYOK" : provider_id) + " / " + model
    }
    public var token: String { updated_at + "/" + artifact_state.rawValue }

    /// The cloud retention deadline and this account's downloaded files
    /// have independent lifetimes. Resolve a job once for both the file
    /// list and every page link in its report.
    public struct PDFEditions: Sendable {
        public let local: [PDFKind: PDFFile]
        public let kinds: [PDFKind]

        public func review(preferred: PDFKind?) -> PDFKind? {
            if let preferred, preferred != .original, kinds.contains(preferred) { return preferred }
            let order: [PDFKind] = [.bilingual, .monolingual]
            return order.first { local[$0] != nil } ?? order.first { kinds.contains($0) }
        }
    }

    public func pdfEditions(in files: [PDFFile], excluding unreadable: Set<String> = []) -> PDFEditions {
        guard !summary else { return PDFEditions(local: [:], kinds: []) }
        var local = [PDFKind: PDFFile]()
        var ambiguous = Set<PDFKind>()
        for file in files where !unreadable.contains(file.digest) && matchesPDF(file) {
            let kind = file.origin.kind
            if let previous = local[kind] {
                // Conflicting restored copies do not establish which
                // translation the quality report actually describes.
                if previous.digest != file.digest { ambiguous.insert(kind) }
                if previous.origin.paper != nil { continue }
            }
            local[kind] = file
        }
        for kind in ambiguous { local.removeValue(forKey: kind) }
        let kinds = PDFKind.allCases.filter { kind in
            if local[kind] != nil { return true }
            if kind == .original { return source.upload_id != nil || (readable && source.type == "paper") }
            return readable && available_outputs.contains(kind.rawValue)
        }
        return PDFEditions(local: local, kinds: kinds)
    }

    public func matchesPDF(_ file: PDFFile) -> Bool {
        guard !summary, file.source == source_sha256, !source_sha256.allSatisfy({ $0 == "0" }),
              file.pages > 0 else { return false }
        if let id = file.origin.paper, id != paper { return false }
        if file.origin.kind == .original {
            return file.digest == source_sha256 && file.origin.task == nil && file.start == 1 &&
                (source_pages == nil || file.pages == source_pages)
        }
        guard status == .succeeded, file.origin.task == id, outputs.contains(file.origin.kind.rawValue),
              let last = end ?? quality?.page_mapping.last?.source_page else { return false }
        return file.start == start && file.pages == last - start + 1 &&
            (file.origin.last == nil || file.origin.last == last)
    }

    public func checked() throws -> Self {
        guard UUID(uuidString: id) != nil, kind == "summary" || kind == "pdf",
              target_language == "zh-CN", source_sha256.matches("^[0-9a-f]{64}$"),
              ["paper", "upload", "text"].contains(source.type),
              !model.isEmpty, !provider_id.isEmpty, (0...100).contains(progress.percent),
              usage.model_requests >= 0, usage.unreported_requests >= 0, !created_at.isEmpty, !updated_at.isEmpty,
              Set(outputs).count == outputs.count, Set(available_outputs).count == available_outputs.count,
              outputs.allSatisfy({ ["text", "monolingual", "bilingual"].contains($0) }),
              available_outputs.allSatisfy(outputs.contains)
        else { throw TranslationError.invalid }
        if let source_match, !["title", "verified", "unconfirmed"].contains(source_match) {
            throw TranslationError.invalid
        }
        guard ["known", "partial", "unknown"].contains(usage_state),
              [usage.total_tokens, usage.prompt_tokens, usage.completion_tokens, usage.retries, usage.reused]
                .compactMap({ $0 }).allSatisfy({ $0 >= 0 }),
              (usage.estimated_cost_usd ?? 0) >= 0 else { throw TranslationError.invalid }
        if let upload = source.upload_id, UUID(uuidString: upload) == nil { throw TranslationError.invalid }
        if let count = source_pages, count < 1 || count > Int32.max || (end ?? count) > count { throw TranslationError.pages }
        try quality?.check(summary: summary, start: start, end: end)
        return self
    }

    public func translationKeyBytes() throws -> Data {
        guard let paper, summary else { throw TranslationError.source }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes]
        return try encoder.encode([paper, source_sha256, target_language, displayModel])
    }
}

public struct TextArtifact: Codable, Sendable {
    public let title, abstract, target_language: String

    public func libraryRecord(for paper: Paper, job: TranslationJob, sourceHash: String, key: String,
                              created: Int) throws -> Translation {
        guard job.readable, job.summary, job.source.type == "text", job.paper == paper.id,
              sourceHash == job.source_sha256,
              target_language == "zh-CN", !title.isEmpty, title.utf16.count <= 4096, abstract.utf16.count <= 150000,
              key.matches("^[0-9a-f]{64}$") else { throw TranslationError.source }
        return Translation(key: key, paperId: paper.id, sourceHash: sourceHash, title: title, abstract: abstract,
                           model: job.displayModel, created: created, signals: job.quality?.reasons.map {
            Translation.Signal(code: $0.code, fields: $0.fields ?? [])
        } ?? [], retainedOnly: job.quality?.level == .retained_only)
    }
}
