import Foundation
import CoreGraphics
import PapersCore

struct FileGrant: Decodable, Sendable {
    let url: String
    let sha256: String
    let bytes: Int
    let position: PDFPosition?
}

/// Publisher files use a cookie-free session. A signed grant must never follow redirects.
private final class FileTransfer: NSObject, URLSessionDownloadDelegate {
    let publisher: String?
    let limit: Int
    init(publisher: String?, limit: Int) {
        self.publisher = publisher
        self.limit = limit
    }
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        guard let publisher, let next = request.url, next.host == publisher, next.scheme == "https",
              next.user == nil, next.password == nil, next.port == nil else { completionHandler(nil); return }
        completionHandler(request)
    }
    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {}
    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64,
                    totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
        if totalBytesWritten > limit || totalBytesExpectedToWrite > limit { downloadTask.cancel() }
    }
}

actor PDFLibrary {
    private static let maxBytes = PDFBackup.maxFileBytes
    private let owner: String
    nonisolated let directory: URL
    private let index: URL
    private let files = FileManager.default
    private var entries: [PDFFile]?
    private let session: URLSession

    init(root: URL, owner: String) {
        self.owner = owner
        directory = root.appending(path: "PDF").appending(path: owner, directoryHint: .isDirectory)
        index = directory.appending(path: "index.json")
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.urlCache = nil
        configuration.timeoutIntervalForRequest = 45
        configuration.timeoutIntervalForResource = 600
        session = URLSession(configuration: configuration)
    }

    func list() throws -> [PDFFile] {
        if let entries { return entries }
        try files.createDirectory(at: directory, withIntermediateDirectories: true,
                                  attributes: [.protectionKey: FileProtectionType.complete])
        // A process termination may have interrupted the one protected copy.
        for url in try files.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)
            where url.pathExtension == "part" && UUID(uuidString: url.deletingPathExtension().lastPathComponent) != nil {
            try files.removeItem(at: url)
        }
        if !files.fileExists(atPath: index.path) { entries = []; return [] }
        let rows = try JSONDecoder().decode([PDFFile].self, from: Data(contentsOf: index))
        try PDFBackup.validate(rows)
        entries = rows
        return rows
    }

    private func commit(_ rows: [PDFFile]) throws {
        try JSONEncoder().encode(rows).write(to: index, options: [.atomic, .completeFileProtection])
        entries = rows
    }

    private nonisolated func url(_ file: PDFFile) -> URL {
        directory.appending(path: file.digest + ".pdf")
    }

    // Visible rows can read a thumbnail without scanning every PDF in the list.
    nonisolated func preview(_ file: PDFFile) -> DocumentAnalysis {
        DocumentAnalysis(url: url(file), previewBytes: file.bytes)
    }

    func open(_ file: PDFFile) throws -> URL {
        guard file.digest.isDigest, let saved = try list().first(where: { $0.id == file.id }),
              file.source == saved.source, file.start == saved.start, file.pages == saved.pages,
              file.bytes == saved.bytes else { throw PDFError.unavailable }
        return try verifiedURL(file)
    }

    private func verifiedURL(_ file: PDFFile) throws -> URL {
        let path = url(file)
        try file.verifyContents(at: path)
        return path
    }

    func exportFiles(progress: @MainActor @Sendable (Int, Int) -> Void) async throws -> ([PDFFile], [URL]) {
        let records = try list()
        var seen = Set<String>()
        let copies = records.filter { seen.insert($0.digest).inserted }
        var urls = [URL]()
        for file in copies {
            try Task.checkCancellation()
            await progress(urls.count + 1, copies.count)
            do { urls.append(try verifiedURL(file)) }
            catch is CancellationError { throw CancellationError() }
            catch { throw PDFError.export(file.origin.title, error.localizedDescription) }
        }
        return (records, urls)
    }

    @discardableResult
    func progress(_ file: PDFFile, viewport: ReadingViewport, at: Int) throws -> Bool {
        var rows = try list()
        guard let i = rows.firstIndex(where: { $0.id == file.id }), (1...file.pages).contains(viewport.page),
              rows[i].visited < at else { return false }
        rows[i].page = viewport.page
        rows[i].x = viewport.point?.x
        rows[i].y = viewport.point?.y
        rows[i].widthRatio = viewport.widthRatio
        rows[i].region = viewport.region
        rows[i].visited = at
        try commit(rows)
        return true
    }

    func clearPositions() throws {
        var rows = try list()
        for i in rows.indices {
            rows[i].visited = 0
            rows[i].page = 1
            rows[i].x = nil
            rows[i].y = nil
            rows[i].widthRatio = nil
            rows[i].region = nil
        }
        try commit(rows)
    }

    func remove(_ file: PDFFile) throws {
        let rows = try list().filter { $0.id != file.id }
        try commit(rows)
        if !rows.contains(where: { $0.digest == file.digest }), files.fileExists(atPath: url(file).path) {
            try files.removeItem(at: url(file))
        }
    }

    func publisher(_ url: URL, paper: Paper) async throws -> PDFFile {
        guard url.scheme == "https", url.absoluteString == paper.pdf_url, let host = url.host,
              url.user == nil, url.password == nil else { throw PDFError.unreadable }
        let task = FileTransfer(publisher: host, limit: Self.maxBytes)
        var request = URLRequest(url: url)
        request.setValue("application/pdf,*/*;q=0.8", forHTTPHeaderField: "Accept")
        let (temp, response) = try await session.download(for: request, delegate: task)
        defer { try? files.removeItem(at: temp) }
        guard let http = response as? HTTPURLResponse else { throw PDFError.unreadable }
        guard http.statusCode == 200 else { throw PDFError.publisher(http.statusCode) }
        return try save(temp, origin: .init(title: paper.title, paper: paper.id), grant: nil)
    }

    func download(_ grant: FileGrant, origin: PDFFile.Origin,
                  matches: @Sendable (PDFFile) -> Bool) async throws -> PDFFile {
        guard let url = PDFGrant.download(grant.url, owner: owner),
              grant.sha256.isDigest, (1...Self.maxBytes).contains(grant.bytes) else { throw CloudError.invalidFile }
        let delegate = FileTransfer(publisher: nil, limit: grant.bytes)
        let (temp, response) = try await session.download(for: URLRequest(url: url), delegate: delegate)
        defer { try? files.removeItem(at: temp) }
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw CloudError.service("ARTIFACT_UNAVAILABLE") }
        return try save(temp, origin: origin, grant: grant, matches: matches)
    }

    func transfer(_ file: PDFFile, to raw: String, reservation: String) async throws {
        guard let url = PDFGrant.upload(raw, owner: owner, reservation: reservation) else {
            throw CloudError.invalidFile
        }
        let path = try open(file)
        var request = URLRequest(url: url)
        request.httpMethod = "PUT"
        request.setValue("application/pdf", forHTTPHeaderField: "Content-Type")
        let (_, response) = try await session.upload(for: request, fromFile: path, delegate: NoRedirect())
        guard let response = response as? HTTPURLResponse, (200...299).contains(response.statusCode) else {
            throw CloudError.service("UPLOAD_FAILED")
        }
    }

    func associate(_ file: PDFFile, with paper: Paper, replacing previous: String?) throws -> PDFFile {
        var rows = try list()
        guard let current = rows.first(where: { $0.id == file.id }) else { throw PDFError.unavailable }
        try verify(current)
        var target = try current.associated(with: paper, replacing: previous)
        if let known = rows.first(where: { $0.id == target.id }), known.visited >= target.visited {
            target = known
        }
        rows.removeAll { $0.id == current.id || $0.id == target.id }
        try commit([target] + rows)
        return target
    }

    func importFile(_ path: URL, paper: Paper?) throws -> PDFFile {
        guard path.isFileURL else { throw PDFError.unreadable }
        let scoped = path.startAccessingSecurityScopedResource()
        defer { if scoped { path.stopAccessingSecurityScopedResource() } }
        let title = paper?.title ?? path.deletingPathExtension().lastPathComponent
        return try save(path, origin: .init(title: title, paper: paper?.id), grant: nil)
    }

    /// Each verified copy commits independently. Interrupted restores can
    /// restart without overwriting a newer position on this phone.
    func restore(_ file: PDFFile, from folder: URL) throws -> Bool {
        try PDFBackup.validate([file])
        guard folder.isFileURL else { throw PDFError.unavailable }
        var rows = try list()
        if let i = rows.firstIndex(where: { $0.id == file.id }), (try? verify(rows[i])) != nil {
            let updated = try rows[i].refreshed(by: file)
            guard rows[i].origin.review == nil, updated.origin.review != nil else { return false }
            rows[i] = updated
            try commit(rows)
            return true
        }
        let scope = folder.startAccessingSecurityScopedResource()
        defer { if scope { folder.stopAccessingSecurityScopedResource() } }
        let child = folder.appending(path: file.digest + ".pdf")
        let info = try child.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
        guard info.isRegularFile == true, info.isSymbolicLink != true,
              info.fileSize == file.bytes else { throw PDFError.unreadable }
        _ = try save(child, origin: file.origin, grant: nil, restoring: file)
        return true
    }

    func verify(_ file: PDFFile) throws {
        let path = try open(file)
        guard let pdf = CGPDFDocument(path as CFURL),
              pdf.isUnlocked, pdf.numberOfPages == file.pages else { throw PDFError.unreadable }
    }

    // Stage once under file protection. Hash and bound the byte stream before parsing it.
    private func save(_ path: URL, origin: PDFFile.Origin, grant: FileGrant?,
                      restoring restored: PDFFile? = nil, matches: (PDFFile) -> Bool = { _ in true }) throws -> PDFFile {
        var rows = try list()
        let staging = directory.appending(path: UUID().uuidString + ".part")
        defer { try? files.removeItem(at: staging) }
        try Data().write(to: staging, options: .completeFileProtection)
        let (bytes, digest) = try PDFFile.inspect(path, copyTo: staging)
        if let grant, grant.bytes != bytes || grant.sha256 != digest { throw CloudError.invalidFile }
        if let restored, restored.bytes != bytes || restored.digest != digest { throw CloudError.invalidFile }
        guard let pdf = CGPDFDocument(staging as CFURL) else { throw PDFError.unreadable }
        guard pdf.isUnlocked else { throw PDFError.locked }
        let count = pdf.numberOfPages
        guard count > 0, pdf.page(at: 1) != nil else { throw PDFError.unreadable }
        if let restored, restored.pages != count { throw PDFError.mapping }
        if let first = origin.first, let last = origin.last, last - first + 1 != count { throw PDFError.mapping }
        var file = restored ?? PDFFile(origin: origin, digest: digest, pages: count, bytes: bytes, added: Date())
        try PDFBackup.validate([file])
        if let saved = rows.first(where: { $0.id == file.id }) { file = try saved.refreshed(by: file) }
        // Check the actual PDF against the job before replacing a local copy or its manifest.
        guard matches(file) else { throw PDFError.mapping }
        let target = url(file)
        if files.fileExists(atPath: target.path) {
            _ = try files.replaceItemAt(target, withItemAt: staging)
        } else { try files.moveItem(at: staging, to: target) }
        rows.removeAll { $0.id == file.id }
        try commit([file] + rows)
        return file
    }
}
