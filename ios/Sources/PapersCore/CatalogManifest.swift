import Foundation

public enum CatalogDeliveryError: LocalizedError, Equatable {
    case unavailable, outdated, unsupported, busy, storage, space, offline
    public var errorDescription: String? {
        switch self {
        case .unavailable: "目录服务暂时不可用。请检查网络后重试。"
        case .outdated: "此目录版本已更换，请在「论文数据」中检查更新。"
        case .unsupported: "新目录需要更新应用。已下载的版本可继续使用。"
        case .busy: "正在处理论文数据，请稍后再试。"
        case .storage: "无法读写论文数据。请检查本机存储空间。"
        case .space: "剩余空间不足。腾出空间后可继续下载，原有目录仍然可用。"
        case .offline: "没有缓存这部分数据。请联网重试，或将检索范围设为已下载的届次。"
        }
    }
}

struct CatalogBlock: Decodable, Sendable {
    struct Pack: Decodable, Sendable {
        let path: String
        let offset, bytes: Int
    }
    let pack: Pack?
    let role, path, sha256: String
    let bytes, max_decoded_bytes, records: Int

    func verify(_ raw: Data) throws {
        guard raw.count == bytes, fingerprint(raw) == sha256 else { throw CatalogError.integrity }
    }
}

struct CatalogManifest: Sendable {
    struct Pin: Decodable, Sendable {
        let snapshot, release: String
        let packs: Int?
    }
    private struct Body: Decodable {
        let release: String
        let contract, page_size, records: Int
        let synthetic: Bool
        let editions: [CatalogInfo.Edition]
    }
    let data: Data
    let info: CatalogInfo

    init(_ data: Data, pin: Pin? = nil, allowFixture: Bool = false) throws {
        guard !data.isEmpty, data.count <= 2 << 20 else { throw CatalogError.integrity }
        let digest = fingerprint(data)
        guard pin == nil || pin?.snapshot == digest,
              let m = try? JSONDecoder().decode(Body.self, from: data),
              pin == nil || pin?.release == m.release,
              allowFixture || !m.synthetic else { throw CatalogError.integrity }
        guard m.contract == 5, m.page_size == 32 else { throw CatalogDeliveryError.unsupported }
        guard m.editions.allSatisfy({ !$0.venue.isEmpty && $0.records > 0 &&
            (0...$0.records).contains($0.coverage.pdf_url) }) else { throw CatalogError.integrity }
        self.data = data
        self.info = CatalogInfo(snapshot: digest, release: m.release, records: m.records,
                                editions: m.editions, synthetic: m.synthetic)
        // The core owns the withdrawal registry, bounds and path policy.
        _ = try CatalogEngine(self)
    }
}
