import Foundation

/// Accept a private Vercel Blob grant only for the account's PDF namespace.
/// Grant authorization and its lifetime are enforced by the storage provider.
public enum PDFGrant {
    private static func parse(_ raw: String) -> URLComponents? {
        guard let parts = URLComponents(string: raw), parts.scheme == "https", parts.host != nil,
              parts.user == nil, parts.password == nil, parts.port == nil, parts.fragment == nil else { return nil }
        for name in ["vercel-blob-delegation", "vercel-blob-signature"] {
            let fields = parts.queryItems?.filter { $0.name == name }
            guard fields?.count == 1, fields?.first?.value?.isEmpty == false else { return nil }
        }
        return parts
    }

    // Only the object key and its expected identity enter the core.
    // The SDK's signed URL and all delegation parameters stay in URLSession.
    private static func matches(_ path: String, owner: String, kind: String, id: String?) -> Bool {
        let command = CatalogEngine.Command(op: "pdf_object", path: path, owner: owner, kind: kind, id: id)
        return (try? CatalogEngine().call(command)) == true
    }

    /// An edition uses its job ID. An uploaded original uses its upload ID.
    /// A publisher original can be leased by several jobs with the same source digest.
    public static func download(_ raw: String, owner: String, kind: PDFKind, id: String?) -> URL? {
        let purpose = kind == .original && id != nil ? "upload" : kind.rawValue
        guard let parts = parse(raw), let host = parts.host,
              host.range(of: #"^[a-z0-9]+\.private\.blob\.vercel-storage\.com$"#, options: .regularExpression) != nil,
              parts.percentEncodedPath.first == "/",
              matches(String(parts.percentEncodedPath.dropFirst()), owner: owner, kind: purpose, id: id)
        else { return nil }
        return parts.url
    }

    public static func upload(_ raw: String, owner: String, reservation: String) -> URL? {
        guard let parts = parse(raw), parts.host == "vercel.com", parts.percentEncodedPath == "/api/blob/",
              let paths = parts.queryItems?.filter({ $0.name == "pathname" }), paths.count == 1,
              let path = paths[0].value, matches(path, owner: owner, kind: "upload", id: reservation)
        else { return nil }
        return parts.url
    }
}
