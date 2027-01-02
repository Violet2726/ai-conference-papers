import SwiftUI
import PapersCore

extension TranslationJob {
    var name: String { file_label ?? paper ?? ("PDF · " + String(source_sha256.prefix(12))) }

    var statusLabel: String {
        switch status {
        case .queued: return "排队中"
        case .cancelling: return "正在取消"
        case .cancelled: return "已取消"
        case .failed: return "失败"
        case .succeeded:
            return switch artifact_state {
            case .expired: "已过期"
            case .deleted: "文件已移除"
            case .unavailable: "文件不可用"
            default: quality?.level == .retained_only ? "仅保留原文" : quality?.level == .review ? "需核对" : "已完成"
            }
        case .running:
            let labels = ["startup": "启动服务", "source": "核对来源", "fetch": "获取原文", "restore": "读取进度",
                          "preflight": "验证 PDF", "parse": "解析版面", "translate": "翻译", "render": "排版",
                          "verify": "核验文件", "publish": "保存文件"]
            return (labels[progress.stage ?? ""] ?? "处理中") + " \(Int(progress.percent))%"
        }
    }

    var sourceLabel: String {
        switch source_version {
        case "proceedings": "正式出版稿"
        case "preprint": "预印本"
        case "review": "评审稿"
        case "linked": "链接导入"
        case "uploaded": "上传文件"
        default: summary ? "目录题名与摘要" : "目录来源"
        }
    }

    var failureMessage: String {
        CloudError.translationFailure(error?.code ?? "") ?? "未能生成完整译文。可依据错误代码检查任务与服务配置。"
    }
}

extension CloudError {
    static func translationFailure(_ code: String) -> String? {
        switch code {
        case "TASK_CANCELLED": "翻译已取消。发出的模型请求仍可能计费。"
        case "PROVIDER_TIMEOUT", "PROVIDER_UNREACHABLE", "PROVIDER_ERROR", "MODEL_RESULT_UNKNOWN":
            "无法确认模型请求的结果，重新提交前请核对提供方用量。"
        case "WORKER_SHUTDOWN", "WORKER_RESTARTED", "TASK_TIMEOUT":
            "任务中断或超时。请先核对用量，有保存的响应时可继续翻译。"
        case "RESUME_UNAVAILABLE": "需要的原文或进度记录已不可用。请核对云端文件和任务期限。"
        case "RESUME_MISMATCH": "原文、模型或翻译设置与原任务不符，无法复用结果。"
        case "PROTECTED_CONTENT_MISMATCH": "公式、数值、引用或其他受保护的内容发生了变化，未发布译文。"
        case "MODEL_OUTPUT_INCOMPLETE", "MODEL_OUTPUT_TRUNCATED": "译文可能不完整。请检查模型输出长度及任务预算。"
        case "MODEL_OUTPUT_INVALID", "MODEL_CAPABILITY_CHECK_FAILED": "模型响应不符合翻译要求，请检查模型兼容性。"
        case "MODEL_LANGUAGE_MISMATCH": "模型未返回简体中文。"
        case "MODEL_REFUSED": "所选模型拒绝了本次翻译请求。"
        case "PROVIDER_REQUEST_REJECTED": "提供方拒绝了请求。请核对模型名称、参数和服务权限。"
        case "PROVIDER_AUTHENTICATION_FAILED", "INVALID_PROVIDER_KEY": "请检查服务地址与模型密钥。"
        case "PROVIDER_RATE_LIMITED": "模型服务限流，请稍后再试。"
        case "MODEL_BUDGET_EXCEEDED": "剩余请求次数或词元可能不足以完成下次调用。请核对用量或缩小翻译范围。"
        case "MODEL_COST_BUDGET_EXCEEDED": "可能超过费用上限，请核对模型单价和用量。"
        case "PAPER_FILE_MISMATCH": "文件首页与论文题名不符。请核对 PDF，或单独翻译该文件。"
        case "PAPER_SOURCE_UNAVAILABLE", "PAPER_SOURCE_DISABLED", "PUBLISHER_ACCESS_REQUIRED", "PUBLISHER_UNAVAILABLE",
             "PUBLISHER_NOT_FOUND", "PUBLISHER_NOT_PDF", "PUBLISHER_TIMEOUT", "PUBLISHER_RATE_LIMITED",
             "PUBLISHER_REDIRECT_BLOCKED", "PUBLISHER_EGRESS_DENIED", "PUBLISHER_INTERRUPTED":
            "未能从出版方取得原文，可导入有权处理的 PDF。"
        case "SNAPSHOT_MISMATCH": TranslationError.stale.errorDescription
        case "INVALID_LIMITS": TranslationError.limits.errorDescription
        case "PAGE_RANGE_OUT_OF_BOUNDS", "INVALID_PAGE_RANGE": TranslationError.pages.errorDescription
        case "INVALID_PDF": "文件不是可用的 PDF，请检查是否加密或损坏。"
        case "UNSUPPORTED_SCANNED_PDF": "扫描文档没有足够的可提取文字，暂时无法翻译。"
        case "PDF_TOO_LARGE", "PDF_PAGE_LIMIT_EXCEEDED": "文件大小或页数超出当前服务限制。"
        case "OUTPUT_COVERAGE_FAILED", "TRANSLATION_COVERAGE_FAILED", "TRANSLATION_TRACKING_INCOMPLETE",
             "OUTPUT_TRANSLATION_MISSING": "无法确认译稿覆盖了所选内容，未发布文件。"
        case "ARTIFACT_UNAVAILABLE": "云端文件已不可用，请检查已下载的副本。"
        case "INVALID_RESULT": "无法核实云端文件与任务的一致性，请刷新任务记录。"
        case "CLOUD_QUOTA": "云端计算额度不足，未能运行任务。"
        case "CLOUD_IMAGE_MISMATCH": "云端翻译环境与任务版本不一致，已停止本次启动。请联系服务维护者核对版本。"
        case "CLOUD_START_FAILED": "云端翻译环境启动失败，请稍后再试。"
        case "CLOUD_BUSY": "已有任务占用该资源，请等待处理完成。"
        default: nil
        }
    }
}

func reviewFields(_ fields: [String]) -> String {
    fields.map { $0 == "title" ? "题名" : $0 == "abstract" ? "摘要" : $0 }.joined(separator: "、")
}

func reviewLabel(_ code: String) -> String {
    switch code {
    case "incomplete_clause": "核对强调内容或链接、省略号附近的文字"
    case "claim_direction": "核对否定、比较、限定词、数值范围和因果方向"
    case "result_assignment": "请对照原文，核对各项得分对应的方法或实验条件"
    case "possible_untranslated": "可能有未翻译段落"
    case "alignment_unverified": "部分段落未能与原文自动对齐"
    case "identifier_fidelity": "核对标识符和数值"
    case "upstream_fallback_used": "部分片段分别翻译，请检查前后衔接"
    case "no_translatable_content": "未找到可翻译的正文"
    case "pdf_links_not_fully_preserved": "部分链接未保留"
    case "pdf_text_not_fully_searchable": "部分文字无法查找"
    case "pdf_variable_accents": "核对变量上方的附加符号"
    case "pdf_math_symbols": "数学符号可能缺失，请对照原文"
    case "pdf_template_preserved": "模板或标注示例保留原文"
    case "pdf_figure_overlay": "图内文字沿用原文"
    case "pdf_listing_fidelity": "检查代码与示例是否完整"
    case "pdf_math_delimiters": "公式或下标的分隔符有变化"
    case "pdf_rule_collision": "检查文字与表线的位置"
    case "terminology_inconsistent": "对照术语建议检查上下文"
    case "terminology_incomplete": "术语表未完整生成，请对照原文核对关键术语"
    default: code
    }
}

struct QualityReport: View {
    let report: TranslationJob.Quality
    let edition: PDFKind?
    var currentSource: Int? = nil
    let locate: (Int) -> Void
    let repair: ((Int) -> Void)?
    @Environment(\.dynamicTypeSize) private var textSize

    private var position: String? {
        guard let edition, let currentSource,
              let row = report.page_mapping.first(where: { $0.source_page == currentSource }) else { return nil }
        let page = "\(edition.label)第 \(row.output_page) 页"
        return row.output_page == currentSource ? page : "\(page) · 原文第 \(currentSource) 页"
    }

    // A document-wide notice has no page evidence. Keep it visible without
    // attributing it to the reader's current page.
    private var findings: [(index: Int, pages: [Int], here: Bool)] {
        report.reasons.enumerated().map { index, reason in
            let pages = report.pages(for: reason)
            return (index: index, pages: pages, here: currentSource.map(pages.contains) ?? false)
        }.sorted { $0.here && !$1.here }
    }

    private func actions(for page: Int) -> some View {
        let layout = textSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 0))
            : AnyLayout(HStackLayout(spacing: 12))
        let output = page - (report.page_mapping.first?.source_page ?? 1) + 1
        return layout {
            if let edition {
                let title = page == currentSource ? "返回当前页" : "前往\(edition.label)第 \(output) 页"
                Button { locate(page) } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(title)
                        if page != output || page == currentSource {
                            Text("原文第 \(page) 页").font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    .contentShape(Rectangle())
                }
                .accessibilityIdentifier("reviewSource-\(page)")
                .accessibilityLabel("\(title)，原文第 \(page) 页")
            } else {
                Text("原文第 \(page) 页").frame(maxWidth: .infinity, alignment: .leading)
            }
            if let repair {
                Button { repair(page) } label: { Text("重译此页…").frame(minHeight: 44) }
                    .accessibilityLabel("设置原文第 \(page) 页的重译")
            }
        }.buttonStyle(.borderless)
    }

    var body: some View {
        Section {
            if report.level == .retained_only {
                Label("只保留了原文，未生成译文。", systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
            } else if report.level == .review {
                Label("请对照原文核对以下内容。", systemImage: "doc.text.magnifyingglass")
            } else { Label("自动检查已完成", systemImage: "checkmark.circle") }
            if !report.page_mapping.isEmpty, let counts = report.coverage {
                VStack(alignment: .leading, spacing: 6) {
                    if let checked = counts.checked_pages, let total = counts.source_pages {
                        LabeledContent("已检查页数", value: "\(checked) / \(total)")
                            .accessibilityElement(children: .ignore)
                            .accessibilityLabel("已检查页数")
                            .accessibilityValue("\(checked) / \(total)")
                            .accessibilityIdentifier("reviewCoverage")
                    }
                    if let required = counts.required, let verified = counts.verified, required > 0 {
                        LabeledContent("通过自动核验的内容单元", value: "\(verified) / \(required)")
                    }
                    if let retained = counts.retained, retained > 0 {
                        LabeledContent("保留原文的内容单元", value: String(retained))
                    }
                }.font(.subheadline).monospacedDigit()
            }
            ForEach(findings, id: \.index) { item in
                let reason = report.reasons[item.index]
                VStack(alignment: .leading, spacing: 8) {
                    Text((item.here ? "本页 · " : "") + reviewLabel(reason.code))
                        .font(.headline).accessibilityAddTraits(.isHeader)
                        .accessibilityIdentifier("reviewReason")
                    if let fields = reason.fields, !fields.isEmpty {
                        Text(reviewFields(fields))
                    }
                    if let n = reason.unverified_block_count { Text("\(n) 个文本块未对齐") }
                    if let share = reason.unverified_source_char_share {
                        Text("最多占单页原文的 " + share.formatted(.percent.precision(.fractionLength(0...2))))
                    }
                    let terms = reason.terminology_terms ?? []
                    if let count = reason.terminology_term_count, count > terms.count {
                        Text(terms.isEmpty ? "待核对术语 \(count) 项" : "共 \(count) 项，列出其中 \(terms.count) 项")
                    }
                    ForEach(Array(terms.enumerated()), id: \.offset) { _, term in
                        Text(verbatim: "\(term.src) → \(term.tgt) · 字面匹配 \(term.rendered_rows)/\(term.source_rows)")
                            .font(.callout).textSelection(.enabled)
                            .accessibilityLabel("\(term.src)，建议译为\(term.tgt)，共 \(term.source_rows) 处，字面匹配 \(term.rendered_rows) 处")
                    }
                    let pages = item.pages
                    if pages.count == 1, let page = pages.first {
                        actions(for: page)
                    } else if !pages.isEmpty {
                        DisclosureGroup("涉及 \(pages.count) 页") {
                            ForEach(pages, id: \.self) { page in actions(for: page) }
                        }
                    }
                }.font(.subheadline)
            }
        } header: {
            if let position {
                Text(position).accessibilityIdentifier("reviewPosition")
            } else {
                Text("质量检查")
            }
        }
        footer: { Text("自动检查未评估语义准确性。引用实验结果与结论前，请对照原文。") }
    }
}
