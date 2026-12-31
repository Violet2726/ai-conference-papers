import Foundation
#if canImport(CryptoKit)
import CryptoKit
#else
import CPlatform
#endif

/// Hash the exact UTF-8 or file bytes that the Web client and Services use.
public func fingerprint(_ bytes: Data) -> String {
    #if canImport(CryptoKit)
    let digest = SHA256.hash(data: bytes)
    #else
    var digest = [UInt8](repeating: 0, count: Int(SHA256_DIGEST_LENGTH))
    bytes.withUnsafeBytes { raw in
        _ = SHA256(raw.bindMemory(to: UInt8.self).baseAddress, raw.count, &digest)
    }
    #endif
    return hexadecimal(digest)
}

func hexadecimal(_ bytes: some Sequence<UInt8>) -> String {
    let alphabet = Array("0123456789abcdef".utf8)
    return String(decoding: bytes.flatMap { [alphabet[Int($0 >> 4)], alphabet[Int($0 & 15)]] }, as: UTF8.self)
}
