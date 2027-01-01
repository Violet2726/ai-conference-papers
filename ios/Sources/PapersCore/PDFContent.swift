import Foundation
#if canImport(CryptoKit)
import CryptoKit
import Darwin
#else
import CPlatform
import Glibc
#endif

public enum PDFError: LocalizedError, Equatable {
    case size, unreadable, locked, unavailable, changed, publisher(Int), mapping
    case export(String, String)
    public var errorDescription: String? {
        switch self {
        case .size: "文件为空或超过 256 MB。"
        case .unreadable: "没有收到完整可读的 PDF。可通过出版页获取文件，再从「文件」导入。"
        case .locked: "此 PDF 受密码保护，请先在设备上解锁。"
        case .unavailable: "此文件不在本机，请重新下载。"
        case .changed: "PDF 与保存时的内容不符。请重新下载或导入原文件。"
        case .export(let title, let reason): "未导出 PDF，无法核对《\(title)》。\(reason)"
        case .publisher(let code): "来源未提供可下载的文件（\(code)）。请检查出版页的访问权限。"
        case .mapping: "文件页数和任务页码不一致，已停止打开。"
        }
    }
}

extension PDFFile {
    /// Check the indexed bytes before handing the file to a reader or another process.
    /// The digest identifies this edition. A translation's source identifies a different file.
    public func verifyContents(at path: URL) throws {
        let actual = try Self.inspect(path, expectedBytes: bytes)
        guard actual.digest == digest else { throw PDFError.changed }
    }

    /// Hash the same bounded stream that is staged on import. Neither the digest nor
    /// the copy should follow a link or read from a device, directory or named pipe.
    public static func inspect(_ path: URL, copyTo staging: URL? = nil,
                               expectedBytes: Int? = nil) throws -> (bytes: Int, digest: String) {
        try Task.checkCancellation()
        guard path.isFileURL else { throw PDFError.unreadable }
        let descriptor = path.withUnsafeFileSystemRepresentation { name in
            name.map { open($0, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC) } ?? -1
        }
        guard descriptor >= 0 else {
            if errno == ELOOP { throw PDFError.changed }
            if errno == ENOENT { throw PDFError.unavailable }
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
        let input = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer { try? input.close() }
        var info = stat()
        guard fstat(descriptor, &info) == 0, info.st_mode & mode_t(S_IFMT) == mode_t(S_IFREG)
        else { throw PDFError.unreadable }
        let size = Int(info.st_size)
        if let expectedBytes, size != expectedBytes { throw PDFError.changed }
        guard (1...PDFBackup.maxFileBytes).contains(size) else { throw PDFError.size }

        #if canImport(CryptoKit)
        var hash = SHA256()
        #else
        guard let hash = EVP_MD_CTX_new() else { throw PDFError.unreadable }
        defer { EVP_MD_CTX_free(hash) }
        guard EVP_DigestInit_ex(hash, EVP_sha256(), nil) == 1 else { throw PDFError.unreadable }
        #endif
        let output = try staging.map { try FileHandle(forWritingTo: $0) }
        var count = 0
        do {
            while let data = try input.read(upToCount: 1 << 20), !data.isEmpty {
                try Task.checkCancellation()
                if count == 0 && !data.starts(with: "%PDF-".utf8) { throw PDFError.unreadable }
                count += data.count
                guard count <= size else { throw PDFError.changed }
                #if canImport(CryptoKit)
                hash.update(data: data)
                #else
                guard data.withUnsafeBytes({ EVP_DigestUpdate(hash, $0.baseAddress, $0.count) }) == 1
                else { throw PDFError.unreadable }
                #endif
                try output?.write(contentsOf: data)
            }
            try output?.close()
        } catch {
            try? output?.close()
            throw error
        }
        guard count == size else { throw PDFError.changed }
        #if canImport(CryptoKit)
        let result = hash.finalize()
        #else
        var result = [UInt8](repeating: 0, count: Int(SHA256_DIGEST_LENGTH))
        guard EVP_DigestFinal_ex(hash, &result, nil) == 1 else { throw PDFError.unreadable }
        #endif
        return (count, hexadecimal(result))
    }
}
