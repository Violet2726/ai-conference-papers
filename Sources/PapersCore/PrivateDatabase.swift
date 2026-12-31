import Foundation
import CPlatform

/// The single "ok" row is emitted only after SQLite has checked every page.
func validPages(in db: OpaquePointer) -> Bool {
    var result: OpaquePointer?
    guard sqlite3_prepare_v2(db, "PRAGMA quick_check(1)", -1, &result, nil) == SQLITE_OK, let result else { return false }
    defer { sqlite3_finalize(result) }
    guard sqlite3_step(result) == SQLITE_ROW, let bytes = sqlite3_column_text(result, 0),
          String(cString: bytes) == "ok", sqlite3_step(result) == SQLITE_DONE else { return false }
    return true
}

/// Confined to one LibraryStore actor. Bindings are copied before Swift buffers leave scope.
final class PrivateDatabase {
    private let handle: OpaquePointer
    private let copyBinding = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

    init(_ url: URL) throws {
        var db: OpaquePointer?
        guard sqlite3_open_v2(url.path, &db, SQLITE_OPEN_CREATE | SQLITE_OPEN_READWRITE | SQLITE_OPEN_NOMUTEX, nil) == SQLITE_OK,
              let db else {
            sqlite3_close(db)
            throw LibraryError.storage
        }
        handle = db
        #if os(iOS)
        try FileManager.default.setAttributes([.protectionKey: FileProtectionType.complete], ofItemAtPath: url.path)
        #endif
        sqlite3_busy_timeout(db, 1500)
        try execute("""
            PRAGMA secure_delete=ON;
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS records(
                slot TEXT PRIMARY KEY, payload BLOB NOT NULL, pending INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS outbox ON records(pending) WHERE pending=1;
            """)
    }
    deinit { sqlite3_close(handle) }

    func verify() throws {
        guard validPages(in: handle) else { throw LibraryError.storage }
    }

    private func execute(_ sql: String) throws {
        guard sqlite3_exec(handle, sql, nil, nil, nil) == SQLITE_OK else { throw LibraryError.storage }
    }

    func transaction<T>(_ perform: () throws -> T) throws -> T {
        try execute("BEGIN IMMEDIATE")
        do {
            let result = try perform()
            try execute("COMMIT")
            return result
        } catch {
            try? execute("ROLLBACK")
            throw error
        }
    }

    private func statement<T>(_ sql: String, key: String?, _ perform: (OpaquePointer) throws -> T) throws -> T {
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(handle, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else { throw LibraryError.storage }
        defer { sqlite3_finalize(stmt) }
        if let key, sqlite3_bind_text(stmt, 1, key, -1, copyBinding) != SQLITE_OK { throw LibraryError.storage }
        return try perform(stmt)
    }

    func scan(_ condition: String, key: String? = nil, _ consume: (Data) throws -> Bool) throws {
        try statement("SELECT payload FROM records " + condition, key: key) { stmt in
            while true {
                let status = sqlite3_step(stmt)
                if status == SQLITE_DONE { return }
                guard status == SQLITE_ROW, let ptr = sqlite3_column_blob(stmt, 0) else { throw LibraryError.storage }
                let data = Data(bytes: ptr, count: Int(sqlite3_column_bytes(stmt, 0)))
                if try !consume(data) { return }
            }
        }
    }

    func get(_ key: String) throws -> Data? {
        var value: Data?
        try scan("WHERE slot=?", key: key) { value = $0; return false }
        return value
    }

    func put(_ key: String, _ bytes: Data, pending: Bool = false) throws {
        try statement("""
            INSERT INTO records (slot,payload,pending) VALUES (?,?,?)
            ON CONFLICT(slot) DO UPDATE SET payload=excluded.payload, pending=excluded.pending
            """, key: key) { stmt in
            let result = bytes.withUnsafeBytes {
                sqlite3_bind_blob(stmt, 2, $0.baseAddress, Int32(bytes.count), copyBinding)
            }
            guard result == SQLITE_OK, sqlite3_bind_int(stmt, 3, pending ? 1 : 0) == SQLITE_OK,
                  sqlite3_step(stmt) == SQLITE_DONE else { throw LibraryError.storage }
        }
    }

    func delete(_ key: String) throws {
        try statement("DELETE FROM records WHERE slot=?", key: key) { stmt in
            guard sqlite3_step(stmt) == SQLITE_DONE else { throw LibraryError.storage }
        }
    }
}
