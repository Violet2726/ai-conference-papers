import Foundation
#if canImport(Darwin)
import Darwin
#else
import Glibc
#endif

/// Both selections refer to immutable objects. Only the small state file is
/// replaced when switching versions, changing scope or cancelling a transfer.
struct CatalogSelection: Codable, Sendable {
    let snapshot: String
    let manifest: Data
    let editions: Set<String>
    let hashes: Set<String>
    let bytes: Int

    init(_ source: CatalogManifest, editions: Set<String> = [], blocks: [CatalogBlock] = []) {
        snapshot = source.info.snapshot
        manifest = source.data
        self.editions = editions
        hashes = Set(blocks.map(\.sha256))
        bytes = blocks.reduce(0) { $0 + $1.bytes }
    }

    func checked(allowFixture: Bool = false, seed: CatalogManifest? = nil) throws -> CatalogManifest {
        // The seed has just passed policy, withdrawal and integrity checks.
        // Reuse it only for byte-identical receipts; matching a label is insufficient.
        let version: CatalogManifest
        if let seed, seed.data == manifest, allowFixture || !seed.info.synthetic { version = seed }
        else { version = try CatalogManifest(manifest, allowFixture: allowFixture) }
        guard version.info.snapshot == snapshot, editions.isSubset(of: version.info.editions.map(\.key)),
              hashes.allSatisfy(\.isDigest), editions.isEmpty == hashes.isEmpty, bytes >= 0
        else { throw CatalogError.integrity }
        return version
    }
}

struct CatalogState: Codable {
    var current: CatalogSelection
    var pending: CatalogSelection?
}

public struct CatalogStorage: Sendable {
    public let editions: Set<String>
    public let offlineBytes, cacheBytes, available: Int
    public let interrupted: Set<String>?
    public let pendingBytes, readyBytes: Int
    public let pendingRelease: String?
    public let needsRepair: Bool
}

/// Confined to one catalog actor. This directory contains only public,
/// replaceable SDK data. Private libraries and PDF files have separate roots.
final class CatalogDisk {
    let root: URL
    private let objects, stateURL: URL
    private(set) var state: CatalogState
    private(set) var damaged = false
    private var checked = [String: Item]()
    private var invalid = Set<String>()
    private let objectPath: String
    private var unmeasured = 0
    private let files = FileManager.default

    init(root: URL, seed: CatalogManifest, activating: CatalogState? = nil) throws {
        self.root = root
        objects = root.appending(path: "blocks", directoryHint: .isDirectory)
        objectPath = objects.path + "/"
        stateURL = root.appending(path: "selection.json")
        state = CatalogState(current: CatalogSelection(seed))
        if let activating { state = activating }
        else if try Self.metadata(stateURL.path) != nil {
            let data: Data
            do { data = try Data(contentsOf: stateURL) }
            catch { throw CatalogDeliveryError.storage }
            do {
                let saved = try JSONDecoder().decode(CatalogState.self, from: data)
                _ = try saved.current.checked(allowFixture: seed.info.synthetic, seed: seed)
                state.current = saved.current
                _ = try saved.pending?.checked(allowFixture: seed.info.synthetic, seed: seed)
                state.pending = saved.pending
            } catch {
                // Keep existing files intact. Only an explicit repair or removal
                // may discard the original selection after a damaged receipt.
                damaged = true
            }
        }
        if try Self.metadata(objects.path, directory: true) == nil {
            try files.createDirectory(at: objects, withIntermediateDirectories: true)
        }
        #if os(iOS)
        var root = root
        var attributes = URLResourceValues()
        attributes.isExcludedFromBackup = true
        try root.setResourceValues(attributes)
        #endif
    }

    func publish(_ next: CatalogState) throws {
        let data = try JSONEncoder().encode(next)
        try write(data, stateURL)
        state = next
        damaged = false
    }

    private func write(_ data: Data, _ target: URL) throws {
        do {
            #if os(iOS)
            try data.write(to: target, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
            #else
            try data.write(to: target, options: .atomic)
            #endif
        } catch let error as CocoaError where error.code == .fileWriteOutOfSpace {
            throw CatalogDeliveryError.space
        } catch { throw CatalogDeliveryError.storage }
    }

    func store(_ data: Data, as block: CatalogBlock) throws {
        try block.verify(data)
        try write(data, objects.appending(path: block.sha256))
        checked[block.sha256] = try item(block.sha256)
        invalid.remove(block.sha256)
        unmeasured += data.count
    }

    /// A missing or damaged block can be fetched. An I/O failure must
    /// surface without starting a network transfer or replacing a file.
    func cached(_ block: CatalogBlock) throws -> Data? {
        let hash = block.sha256
        guard let stamp = try item(hash) else {
            checked.removeValue(forKey: hash)
            return nil
        }
        do {
            guard stamp.bytes == block.bytes else { throw CatalogError.integrity }
            let file = try FileHandle(forReadingFrom: objects.appending(path: hash))
            defer { try? file.close() }
            guard let data = try file.read(upToCount: block.bytes + 1), data.count == block.bytes
            else { throw CatalogError.integrity }
            if checked[hash] != stamp {
                try block.verify(data)
                checked[hash] = stamp
                invalid.remove(hash)
            }
            return data
        } catch CatalogError.integrity {
            checked.removeValue(forKey: hash)
            invalid.insert(hash)
            return nil
        } catch { throw CatalogDeliveryError.storage }
    }

    func read(_ block: CatalogBlock) throws -> Data {
        guard let bytes = try cached(block) else { throw CatalogError.integrity }
        return bytes
    }

    func has(_ block: CatalogBlock) throws -> Bool {
        let key = block.sha256
        guard let stamp = try item(key) else {
            checked.removeValue(forKey: key)
            return false
        }
        if stamp.bytes == block.bytes, checked[key] == stamp { return true }
        return try cached(block) != nil
    }

    @discardableResult
    func audit(_ block: CatalogBlock) throws -> Data {
        checked.removeValue(forKey: block.sha256)
        return try read(block)
    }

    var available: Int {
        #if os(iOS)
        if let bytes = try? root.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
            .volumeAvailableCapacityForImportantUsage { return Int(bytes) }
        #endif
        let attributes = try? files.attributesOfFileSystem(forPath: root.path)
        return (attributes?[.systemFreeSize] as? NSNumber)?.intValue ?? -1
    }

    private struct Item: Equatable {
        let hash: String
        let bytes: Int
        let inode: UInt64
        let modified, changed: timespec
        static func == (lhs: Self, rhs: Self) -> Bool {
            lhs.inode == rhs.inode && lhs.hash == rhs.hash && lhs.bytes == rhs.bytes &&
                lhs.modified.tv_sec == rhs.modified.tv_sec && lhs.modified.tv_nsec == rhs.modified.tv_nsec &&
                lhs.changed.tv_sec == rhs.changed.tv_sec && lhs.changed.tv_nsec == rhs.changed.tv_nsec
        }
    }

    // Only absence is a cache miss. Never download over an unreadable
    // object, a directory or a link, or follow a redirected blocks folder.
    private static func metadata(_ path: String, directory: Bool = false) throws -> stat? {
        var info = stat()
        guard lstat(path, &info) == 0 else {
            if errno == ENOENT { return nil }
            throw CatalogDeliveryError.storage
        }
        guard info.st_mode & mode_t(S_IFMT) == mode_t(directory ? S_IFDIR : S_IFREG)
        else { throw CatalogDeliveryError.storage }
        return info
    }

    // The change timestamp also moves when a same-size edit restores mtime.
    private func item(_ hash: String) throws -> Item? {
        guard let info = try Self.metadata(objectPath + hash) else { return nil }
        #if canImport(Darwin)
        let modified = info.st_mtimespec, changed = info.st_ctimespec
        #else
        let modified = info.st_mtim, changed = info.st_ctim
        #endif
        return Item(hash: hash, bytes: Int(info.st_size), inode: UInt64(info.st_ino),
                    modified: modified, changed: changed)
    }

    private func inventory() throws -> [Item] {
        try files.contentsOfDirectory(atPath: objects.path).compactMap { hash in
            guard hash.isDigest else { return nil }
            return try item(hash)
        }
    }

    func reusable() throws -> [String: Int] {
        // The picker can reject a truncated object using the inventory
        // alone. Every retained object still needs its digest at install.
        try Dictionary(uniqueKeysWithValues: inventory().compactMap { item in
            invalid.contains(item.hash) ? nil : (item.hash, item.bytes)
        })
    }

    func status() throws -> CatalogStorage {
        let items = try inventory()
        let saved = state.current.hashes, pending = state.pending?.hashes ?? []
        var offline = 0, ready = 0, cache = 0
        for item in items {
            if pending.contains(item.hash), !invalid.contains(item.hash) { ready += item.bytes }
            if saved.contains(item.hash) { offline += item.bytes }
            else if !pending.contains(item.hash) { cache += item.bytes }
        }
        let version = try state.pending?.checked(allowFixture: true)
        return CatalogStorage(editions: state.current.editions, offlineBytes: offline, cacheBytes: cache,
                              available: available, interrupted: state.pending?.editions,
                              pendingBytes: state.pending?.bytes ?? 0, readyBytes: ready,
                              pendingRelease: version?.info.release,
                              needsRepair: damaged || !saved.isDisjoint(with: invalid) || offline != state.current.bytes)
    }

    func remove(_ hashes: Set<String>) throws {
        let retained = state.current.hashes.union(state.pending?.hashes ?? [])
        let unwanted = hashes.subtracting(retained)
        guard !unwanted.isEmpty else { return }
        let directory = open(objects.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard directory >= 0 else { throw CatalogDeliveryError.storage }
        defer { _ = close(directory) }
        for key in unwanted where key.isDigest {
            checked.removeValue(forKey: key)
            invalid.remove(key)
            // A receipt authorizes a single block, never recursive removal.
            if unlinkat(directory, key, 0) != 0 && errno != ENOENT { throw CatalogDeliveryError.storage }
        }
    }

    func trim(clear: Bool = false) throws {
        guard clear || (!damaged && unmeasured > 4 << 20) else { return }
        let retained = state.current.hashes.union(state.pending?.hashes ?? [])
        let cache = try inventory().filter { !retained.contains($0.hash) }.sorted { $0.modified.tv_sec < $1.modified.tv_sec }
        var bytes = cache.reduce(0) { $0 + $1.bytes }
        let target = clear ? 0 : 24 << 20
        var unwanted = Set<String>()
        for item in cache {
            if bytes <= target { break }
            unwanted.insert(item.hash)
            bytes -= item.bytes
        }
        try remove(unwanted)
        unmeasured = 0
    }
}
