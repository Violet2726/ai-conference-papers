import Foundation

/// Accept a private Vercel Blob grant only for the account's PDF namespace.
/// Grant authorization and its lifetime are enforced by the storage provider.
public enum PDFGrant {
    private static func parse(_ raw: String, owner: String) -> URLComponents? {
        guard UUID(uuidString: owner) != nil,
              let parts = URLComponents(string: raw), parts.scheme == "https", parts.host != nil,
              parts.user == nil, parts.password == nil, parts.port == nil, parts.fragment == nil else { return nil }
        for name in ["vercel-blob-delegation", "vercel-blob-signature"] {
            let fields = parts.queryItems?.filter { $0.name == name }
            guard fields?.count == 1, fields?.first?.value?.isEmpty == false else { return nil }
        }
        return parts
    }

    public static func download(_ raw: String, owner: String) -> URL? {
        guard let parts = parse(raw, owner: owner), let host = parts.host,
              host.range(of: #"^[a-z0-9]+\.private\.blob\.vercel-storage\.com$"#, options: .regularExpression) != nil,
              parts.percentEncodedPath.hasPrefix("/papers/" + owner + "/"),
              parts.percentEncodedPath.hasSuffix(".pdf"),
              !parts.percentEncodedPath.contains("%"), !parts.path.contains("..") else { return nil }
        return parts.url
    }

    public static func upload(_ raw: String, owner: String, reservation: String) -> URL? {
        guard UUID(uuidString: reservation) != nil, let parts = parse(raw, owner: owner),
              parts.host == "vercel.com", parts.percentEncodedPath == "/api/blob/",
              let paths = parts.queryItems?.filter({ $0.name == "pathname" }), paths.count == 1,
              paths[0].value == "papers/" + owner + "/uploads/" + reservation + ".pdf" else { return nil }
        return parts.url
    }
}
