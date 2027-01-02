import Foundation

/// Combine only adjacent missing objects in the same authenticated pack.
/// A resume can skip arbitrary already-verified members, including the middle
/// of a pack. No extra abstracts are requested for a partial selection.
struct CatalogBatch: Sendable {
    let path: String
    let size: Int
    private(set) var span: Range<Int>
    private(set) var blocks: [CatalogBlock]
    var range: Range<Int>? { span.count == size ? nil : span }

    private init(_ block: CatalogBlock, pack: CatalogBlock.Pack?) {
        path = pack?.path ?? block.path
        size = pack?.bytes ?? block.bytes
        let start = pack?.offset ?? 0
        span = start..<(start + block.bytes)
        blocks = [block]
    }

    static func group(_ missing: [CatalogBlock], packed: Bool) throws -> [Self] {
        var batches = [Self]()
        for block in missing {
            let pack = packed ? block.pack : nil
            if let pack {
                guard (1...1 << 20).contains(pack.bytes), pack.offset >= 0,
                      block.bytes > 0, pack.offset <= pack.bytes - block.bytes
                else { throw CatalogError.integrity }
                if let i = batches.indices.last, batches[i].path == pack.path,
                   batches[i].size == pack.bytes, batches[i].span.upperBound == pack.offset {
                    batches[i].span = batches[i].span.lowerBound..<(pack.offset + block.bytes)
                    batches[i].blocks.append(block)
                    continue
                }
            }
            batches.append(Self(block, pack: pack))
        }
        return batches
    }

    func store(_ bytes: Data, on disk: CatalogDisk) throws {
        guard bytes.count == span.count else { throw CatalogError.integrity }
        var start = bytes.startIndex
        for block in blocks {
            try Task.checkCancellation()
            let end = start + block.bytes
            if try !disk.has(block) {
                let data = blocks.count == 1 ? bytes : bytes.subdata(in: start..<end)
                try disk.store(data, as: block)
            }
            start = end
        }
    }
}
