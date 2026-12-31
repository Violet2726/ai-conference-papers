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
        switch error?.code {
        case "PROVIDER_TIMEOUT": "模型服务未能在时限内响应。可检查服务状态或选择其他模型。"
        case "PROTECTED_CONTENT_MISMATCH": "公式、数值、引用或其他受保护的内容发生了变化，未发布译文。"
        case "MODEL_OUTPUT_INCOMPLETE": "译文可能不完整。请检查模型输出长度及任务预算。"
        case "MODEL_OUTPUT_INVALID": "模型响应格式不符合要求。请检查模型兼容性。"
        case "MODEL_LANGUAGE_MISMATCH": "未收到符合目标语言的译文。"
        case "TRANSLATION_COVERAGE_FAILED", "OUTPUT_TRANSLATION_MISSING": "译稿内容覆盖不足。"
        case "SOURCE_UNAVAILABLE", "SOURCE_BLOCKED", "SOURCE_DOWNLOAD_FAILED": "无法读取出版方文件。可导入有权使用的原文 PDF。"
        case "PAGE_RANGE_OUT_OF_BOUNDS": "指定范围超出原文页数。"
        case "BUDGET_EXCEEDED", "TOKEN_LIMIT_EXCEEDED": "达到用量上限，请检查任务用量。"
        case "PROVIDER_AUTH_FAILED", "PROVIDER_KEY_REQUIRED": "请检查服务地址与模型密钥。"
        case "PROVIDER_RATE_LIMITED": "模型服务限流，请稍后再试。"
        default: "未能生成完整译文。可依据错误代码检查任务与服务配置。"
        }
    }
}

func reviewLabel(_ code: String) -> String {
    switch code {
    case "incomplete_clause": "检查链接或省略号附近是否漏译"
    case "claim_direction": "核对否定、比较与因果关系"
    case "possible_untranslated": "可能有未翻译段落"
    case "alignment_unverified": "部分段落未能与原文自动对齐"
    case "identifier_fidelity": "核对标识符和数值"
    case "upstream_fallback_used": "部分片段分别翻译，请检查前后衔接"
    case "no_translatable_content": "未找到可翻译的正文"
    case "pdf_links_not_fully_preserved": "部分链接未保留"
    case "pdf_text_not_fully_searchable": "部分文字无法查找"
    case "pdf_variable_accents": "核对变量上方的附加符号"
    case "pdf_template_preserved": "模板或标注示例保留原文"
    case "pdf_figure_overlay": "图内文字沿用原文"
    case "pdf_listing_fidelity": "检查代码与示例是否完整"
    case "pdf_math_delimiters": "公式或下标的分隔符有变化"
    case "pdf_rule_collision": "检查文字与表线的位置"
    case "terminology_inconsistent": "术语译法可能不一致"
    default: code
    }
}

struct QualityReport: View {
    let job: TranslationJob
    let report: TranslationJob.Quality
    let locate: (Int) -> Void
    let repair: (Int) -> Void

    var body: some View {
        Section {
            if report.level == .retained_only {
                Label("只保留了原文，未生成译文。", systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
            } else if report.level == .review {
                Label("请对照原文核对以下内容。", systemImage: "doc.text.magnifyingglass")
            } else { Label("自动检查已完成", systemImage: "checkmark.circle") }
            ForEach(Array(report.reasons.enumerated()), id: \.offset) { _, reason in
                VStack(alignment: .leading, spacing: 8) {
                    Text(reviewLabel(reason.code)).font(.headline)
                    if let fields = reason.fields, !fields.isEmpty {
                        Text(fields.map { $0 == "title" ? "题名" : $0 == "abstract" ? "摘要" : $0 }.joined(separator: "、"))
                    }
                    if let n = reason.unverified_block_count { Text("\(n) 个文本块未对齐") }
                    if let share = reason.unverified_source_char_share {
                        Text("最多占单页原文的 " + share.formatted(.percent.precision(.fractionLength(0...2))))
                    }
                    ForEach(Array((reason.terminology_terms ?? []).enumerated()), id: \.offset) { _, term in
                        Text(verbatim: "\(term.src) → \(term.tgt) · 字面匹配 \(term.rendered_rows)/\(term.source_rows)")
                            .font(.callout).textSelection(.enabled)
                    }
                    let pages = reason.source_pages ?? (reason.output_pages ?? []).map { job.start + $0 - 1 }
                    if !pages.isEmpty {
                        DisclosureGroup("涉及 \(pages.count) 页") {
                            ForEach(pages, id: \.self) { page in
                                HStack {
                                    Button("原文第 \(page) 页") { locate(page) }
                                    Spacer()
                                    Button("重译此页") { repair(page) }
                                }.buttonStyle(.borderless).disabled(!job.readable).padding(.vertical, 5)
                            }
                        }
                    }
                }.font(.subheadline)
            }
        } header: { Text("质量检查") }
        footer: { Text("自动检查未评估语义准确性。引用实验结果与结论前，请对照原文。") }
    }
}
