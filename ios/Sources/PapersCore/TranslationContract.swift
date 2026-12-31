import Foundation

public enum TranslationError: LocalizedError, Equatable {
    case invalid, unsupported, source, quality, limits, empty, pages, model, stale, permission
    public var errorDescription: String? {
        switch self {
        case .invalid: "翻译服务返回了无法验证的记录。"
        case .unsupported: "此服务暂不支持所选翻译。"
        case .source: "文件来源与论文记录不符，请核对版本。"
        case .quality: "质检数量或页码与译稿不符。"
        case .limits: "请检查请求、词元和时长限制。"
        case .empty: "请选择至少一种 PDF 译稿。"
        case .pages: "请检查起止页和原文总页数。"
        case .model: "模型或服务地址无效。请使用兼容 API 的 HTTPS 基础地址。"
        case .stale: "云端与本机目录版本不同。可使用已核对的原文 PDF 发起翻译。"
        case .permission: "请先确认有权将论文发送给所选服务。"
        }
    }
}

public enum PageSelection: Codable, Sendable, Equatable {
    case all
    case pages(Int, Int)
    private struct Span: Codable { let first, last: Int }

    public init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if (try? c.decode(String.self)) == "all" { self = .all; return }
        let span = try c.decode(Span.self)
        guard span.first > 0, span.last >= span.first, span.last <= Int32.max else { throw TranslationError.pages }
        self = .pages(span.first, span.last)
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .all: try c.encode("all")
        case .pages(let first, let last):
            guard first > 0, last >= first, last <= Int32.max else { throw TranslationError.pages }
            try c.encode(Span(first: first, last: last))
        }
    }
}

public struct CloudModel: Codable, Identifiable, Sendable, Equatable {
    public let id, model, label, base_url: String
    public let version: Int
    public let reasoning, is_default, has_key: Bool
    public let legacy_max_tokens, json_mode: Bool?

    /// Apply the same normalization as the server. Reject credentials and private names locally.
    public static func endpoint(_ raw: String) -> String? {
        let trimmed = raw.trimmed
        guard trimmed.utf8.count <= 512, !trimmed.contains(".."), !trimmed.matches(#"/\.(?:/|$)"#),
              trimmed.matches(#"(?i)^https://[a-z\d.-]+(?::443)?(?:/[a-z\d._~/-]*)?$"#),
              let url = URLComponents(string: trimmed), let host = url.host?.lowercased(),
              host.utf8.count <= 253, host.matches(#"^(?:[a-z\d](?:[a-z\d-]{0,61}[a-z\d])?\.)+[a-z]{2,63}$"#),
              !host.matches(#"\.(?:localhost|local|internal|home\.arpa)$"#) else { return nil }
        var path = url.path
        while path.last == "/" { path.removeLast() }
        guard !path.contains("//"), !path.matches(#"(?i)/(?:chat/completions|models)$"#) else { return nil }
        return "https://" + host + path
    }

    public var valid: Bool {
        id.matches("^m[a-f0-9]{32}$") && Self.endpoint(base_url) == base_url && version > 0 &&
        !model.isEmpty && model.utf16.count <= 200 && !label.isEmpty && label.utf16.count <= 100
    }
}

public struct Upload: Codable, Identifiable, Sendable, Equatable {
    public let origin, label, expires_at: String?
    public let upload_id, sha256: String
    public let bytes, pages: Int
    public var id: String { upload_id }
    public var valid: Bool {
        UUID(uuidString: upload_id) != nil && sha256.matches("^[0-9a-f]{64}$") && bytes > 0 && pages > 0 && pages <= Int32.max
    }
}

public struct Features: Codable, Sendable {
    public struct Limits: Codable, Sendable {
        public let max_pdf_bytes, max_pdf_pages, max_active_jobs, requests, input_tokens, output_tokens, seconds: Int
    }
    public let instance_id, api_version: String
    public let snapshot, engine: String?
    public let ready, pdf, summary, paper_source: Bool
    public let target_languages: [String]
    public let limits: Limits
    public var compatible: Bool {
        UUID(uuidString: instance_id) != nil && api_version == "1" && target_languages.contains("zh-CN") &&
        limits.max_pdf_bytes > 0 && limits.max_active_jobs > 0 && limits.max_pdf_pages > 0 &&
        limits.requests > 0 && limits.seconds > 0 && limits.input_tokens >= 128 && limits.output_tokens >= 128
    }
}

public struct ModelBudget: Codable, Sendable, Equatable {
    public let requests, input_tokens, output_tokens, seconds: Int

    public init(requests: Int, input: Int, output: Int, seconds: Int) {
        self.requests = requests
        self.input_tokens = input
        self.output_tokens = output
        self.seconds = seconds
    }

    public func check(limits: Features.Limits, summary: Bool) throws {
        guard requests >= 1, requests <= (summary ? min(3, limits.requests) : limits.requests),
              seconds >= 1, seconds <= limits.seconds, input_tokens >= 128, input_tokens <= limits.input_tokens,
              output_tokens >= 128, output_tokens <= limits.output_tokens else { throw TranslationError.limits }
    }
}

public struct TranslationOrder: Encodable, Sendable {
    public enum Source: Sendable {
        case text(Paper)
        case paper(Paper, String)
        case upload(Upload, paper: String?)
    }
    public let kind, provider_id, model: String
    public let target_language = "zh-CN"
    public let rights_confirmed: Bool
    public let source: [String: String]
    public let outputs: [String]
    public let pages: PageSelection?
    public let limits: ModelBudget

    public init(source: Source, profile: CloudModel, features: Features, budget: ModelBudget, consent: Bool,
                pages: PageSelection = .all, translated: Bool = true, bilingual: Bool = true) throws {
        guard consent else { throw TranslationError.permission }
        guard profile.valid else { throw TranslationError.model }
        guard features.compatible, features.ready else { throw TranslationError.unsupported }
        rights_confirmed = consent
        model = profile.model
        provider_id = profile.id
        limits = budget
        if case .text(let card) = source {
            guard features.summary, !card.title.trimmed.isEmpty, card.title.utf16.count <= 1200,
                  (card.abstract ?? "").utf16.count <= 24000 else { throw TranslationError.unsupported }
            try budget.check(limits: features.limits, summary: true)
            self.source = ["type": "text", "reader_paper_id": card.id, "title": card.title, "abstract": card.abstract ?? ""]
            kind = "summary"
            outputs = ["text"]
            self.pages = nil
        } else {
            guard features.pdf else { throw TranslationError.unsupported }
            try budget.check(limits: features.limits, summary: false)
            guard translated || bilingual else { throw TranslationError.empty }
            kind = "pdf"
            outputs = (translated ? ["monolingual"] : []) + (bilingual ? ["bilingual"] : [])
            self.pages = pages
            var maximum = features.limits.max_pdf_pages
            switch source {
            case .paper(let card, let snapshot):
                guard features.paper_source && snapshot == features.snapshot else { throw TranslationError.stale }
                self.source = ["type": "paper", "paper_id": card.id, "snapshot": snapshot]
            case .upload(let upload, let link):
                guard upload.valid, upload.bytes <= features.limits.max_pdf_bytes else { throw TranslationError.source }
                maximum = min(maximum, upload.pages)
                var object = ["type": "upload", "upload_id": upload.id]
                object["reader_paper_id"] = link
                self.source = object
            case .text: throw TranslationError.invalid
            }
            if case .pages(let first, let last) = pages, first < 1 || first > last || last > maximum {
                throw TranslationError.pages
            }
        }
    }
}

public struct TranslationRequest: Encodable, Sendable {
    public let order: TranslationOrder
    public let model_id: String
    public let version: Int
    public let key, file_label, resume_from, repair_from: String?
    public let retain: Bool?

    public init(order: TranslationOrder, profile: CloudModel, key: String?, keep: Bool?, label: String?,
                resume: String? = nil, repair: String? = nil) throws {
        guard order.provider_id == profile.id, order.model == profile.model,
              profile.has_key || key != nil else { throw TranslationError.model }
        if let key, !key.matches("^[!-~]{8,8192}$") { throw TranslationError.model }
        guard resume == nil || repair == nil else { throw TranslationError.invalid }
        self.order = order
        version = profile.version
        model_id = profile.id
        self.key = key
        file_label = label
        resume_from = resume
        repair_from = repair
        retain = order.kind == "pdf" ? keep : nil
    }
}

public extension Paper {
    /// Lexicographic object keys and UTF-8 match the SDK/Services source digest.
    func summarySourceBytes() throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        return try encoder.encode(["abstract": (abstract ?? "").trimmed, "title": title.trimmed])
    }
}
