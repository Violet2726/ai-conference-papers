import Foundation
import CPlatform

/// Reserve one contiguous input, then copy the answer before the next call.
/// The handle never moves between actors. It has no file or network access.
final class CatalogEngine {
    struct Command: Encodable {
        let op: String
        var snapshot: String?
        var synthetic: Bool?
        var text: String?
        var names: [String]?
        var editions: [String]?
        var query: Query?
        var ids: [String]?
        var input: String?
        var path: String?
        var owner: String?
        var kind: String?
        var id: String?
        var role: String?
        var pages: [Int]?
        var page: Int?
        var page_height: Double?
        var side: ReadingLandmark.Side?
        var width: Int?
        var height: Int?
        var keys: [String]?
        var ordinals: [Int]?
        var offset: Int?
        var limit: Int?
        var previews: Bool?
        var format: String?
        var start: Bool?
        var end: Bool?
    }

    struct Missing: Error { let blocks: [CatalogBlock] }
    struct Ambiguous: Error { let ordinals: [Int] }

    private struct Detail: Decodable {
        let ordinals: [Int]?
        let reason: String?
        let position: Int?

        var message: String {
            switch reason {
            case "unknown_filter", "invalid_filter": return "请检查筛选条件，或在当前目录中重新选择。"
            case "unknown_edition", "empty_scope": return "所选会议、年份和届次没有交集，请调整检索范围。"
            case "invalid_author": return "请检查作者姓名。最多可输入 160 个字符。"
            case "invalid_identifier", "invalid_doi", "invalid_link": return "无法识别这个标识或链接，请检查是否完整。"
            case "invalid_text": return "请检查查询内容。最多可输入 512 个字符。"
            case "no_tokens": return "请输入论文标题、关键词或标识。"
            case "too_many_atoms": return "查询条件过多，请减少关键词或短语。"
            case "prefix": return "请在至少三个字符后使用词尾星号。"
            case "too_many_prefix_terms": return "前缀匹配过多，请再输入几个字母。"
            case "exclusion_needs_scope": return "请添加关键词或限定检索范围，再使用排除条件。"
            case "or_group": return "请在 OR 两侧填写检索条件。"
            default:
                if let position { return "请检查第 \(position + 1) 个字符附近的检索语法。" }
                return "请检查检索条件与引号。"
            }
        }
    }

    private struct Reply<T: Decodable>: Decodable {
        let result: T?
        let code: String?
        let details: Detail?
        let need: [CatalogBlock]?
    }

    private let handle: OpaquePointer
    private let encode = JSONEncoder()
    private let decode = JSONDecoder()

    init() throws {
        guard acp_abi() == 2, let handle = acp_new() else { throw CatalogDeliveryError.unsupported }
        self.handle = handle
        encode.outputFormatting = .withoutEscapingSlashes
    }

    deinit { acp_free(handle) }

    convenience init(_ version: CatalogManifest) throws {
        try self.init()
        let abi: Int = try call(.init(op: "open", snapshot: version.info.snapshot, synthetic: version.info.synthetic),
                                body: version.data)
        guard abi == 2 else { throw CatalogDeliveryError.unsupported }
    }

    func call<T: Decodable>(_ command: Command, body: Data = Data()) throws -> T {
        let input = try encode.encode(command)
        guard input.count <= 2 << 20, body.count <= 64 << 20,
              let bytes = acp_reserve(handle, input.count + body.count) else { throw CatalogError.integrity }
        input.copyBytes(to: bytes, count: input.count)
        if !body.isEmpty { body.copyBytes(to: bytes.advanced(by: input.count), count: body.count) }
        let count = acp_run(handle, input.count)
        guard count > 0, let address = acp_output(handle),
              let reply = try? decode.decode(Reply<T>.self, from: Data(bytes: address, count: count))
        else { throw CatalogError.integrity }
        if let result = reply.result { return result }
        if let blocks = reply.need, !blocks.isEmpty { throw Missing(blocks: blocks) }
        switch reply.code {
        case "INVALID_QUERY": throw CatalogError.invalid(reply.details?.message ?? "无效的检索条件。")
        case "NOT_FOUND": throw CatalogError.missing
        case "AMBIGUOUS_ID":
            guard let ordinals = reply.details?.ordinals else { throw CatalogError.integrity }
            throw Ambiguous(ordinals: ordinals)
        case "CONTRACT_UNSUPPORTED": throw CatalogDeliveryError.unsupported
        case "SNAPSHOT_WITHDRAWN": throw CatalogDeliveryError.outdated
        default: throw CatalogError.integrity
        }
    }

    func feed(_ block: CatalogBlock, _ data: Data) throws {
        let accepted: Bool = try call(.init(op: "feed", path: block.path), body: data)
        guard accepted else { throw CatalogError.integrity }
    }
}

extension Catalog {
    /// Supply verified bytes as we read them. Do not open every file twice
    /// on the first search after launch or keep an entire batch in memory.
    func supply(_ blocks: [CatalogBlock], to target: CatalogEngine, snapshot: String,
                cellular: Bool) async throws {
        var missing = [CatalogBlock]()
        for block in blocks {
            try Task.checkCancellation()
            if let bytes = try disk.cached(block) { try target.feed(block, bytes) }
            else { missing.append(block) }
        }
        guard !missing.isEmpty else { return }
        try await fetchMissing(missing, snapshot: snapshot, cellular: cellular)
        for block in missing {
            try Task.checkCancellation()
            try target.feed(block, disk.read(block))
        }
    }

    /// Missing data suspends only the requesting operation. Replaying the
    /// original command re-establishes the query after actor reentrancy.
    func request<T: Decodable>(_ command: CatalogEngine.Command, body: Data = Data()) async throws -> T {
        while true {
            try Task.checkCancellation()
            do { return try engine.call(command, body: body) }
            catch let missing as CatalogEngine.Missing {
                try await supply(missing.blocks, to: engine, snapshot: info.snapshot, cellular: true)
            } catch let conflict as CatalogEngine.Ambiguous {
                let records = try await records(conflict.ordinals, detail: false)
                throw CatalogError.ambiguous(records.map(\.id))
            }
        }
    }
}
