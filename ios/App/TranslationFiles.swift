import Foundation
import PapersCore

extension TranslationCenter {
    private struct Reservation: Decodable, Sendable {
        let upload: Upload?
        let id, url: String?
    }
    private struct Reserve: Encodable, Sendable {
        let bytes: Int
        let sha256: String
        let rights_confirmed: Bool
    }

    func upload(_ file: PDFFile, from library: PDFLibrary, consent: Bool) async throws -> Upload {
        guard consent else { throw TranslationError.permission }
        guard let features, file.bytes <= features.limits.max_pdf_bytes else { throw CloudError.service("PDF_TOO_LARGE") }
        // Validate the user's selected copy before reusing a remote file or
        // creating a reservation. A PUT checks it again after the network wait.
        _ = try await library.open(file)
        if let existing = uploads.first(where: { $0.sha256 == file.digest && $0.bytes == file.bytes }) {
            guard existing.pages == file.pages else { throw TranslationError.source }
            return existing
        }
        let op = try await begin("upload")
        defer { endOperation() }
        do {
            let body = Reserve(bytes: file.bytes, sha256: file.digest, rights_confirmed: consent)
            let reservation: Reservation = try await cloud.post(.translation, "uploads", body, key: op.id)
            let result: Upload
            if let existing = reservation.upload {
                result = existing
            } else {
                guard let url = reservation.url, let id = reservation.id, UUID(uuidString: id) != nil else {
                    throw TranslationError.invalid
                }
                try await library.transfer(file, to: url, reservation: id)
                result = try await cloud.request(.translation, "uploads/" + id, method: "POST")
                guard result.id == id else { throw TranslationError.source }
            }
            guard result.sha256 == file.digest, result.bytes == file.bytes, result.pages == file.pages else {
                throw TranslationError.source
            }
            try track(result)
            try await clear(op)
            return result
        } catch {
            if let resolved = try? await resolve(op), let item = resolved.upload,
               item.sha256 == file.digest && item.bytes == file.bytes && item.pages == file.pages { return item }
            throw error
        }
    }

    func text(for job: TranslationJob) async throws -> TextArtifact {
        if let request = inFlight[job.id] { return try await request.value }
        let request = Task { try await fetchText(for: job) }
        inFlight[job.id] = request
        defer { inFlight[job.id] = nil }
        return try await request.value
    }

    private func fetchText(for job: TranslationJob) async throws -> TextArtifact {
        guard job.summary, job.readable, job.available_outputs.contains("text") else { throw TranslationError.invalid }
        let (bytes, response) = try await cloud.fetch(.translation, "translations/\(job.id)/artifacts/text")
        guard bytes.count <= 4 << 20,
              let checksum = response.value(forHTTPHeaderField: "X-Content-SHA256"),
              checksum == fingerprint(bytes) else { throw CloudError.invalidFile }
        let text = try JSONDecoder().decode(TextArtifact.self, from: bytes)
        guard text.target_language == "zh-CN", !text.title.isEmpty, text.abstract.utf16.count <= 150000 else {
            throw CloudError.invalidFile
        }
        return text
    }

    func original(_ upload: Upload, workspace: Workspace) async throws -> PDFFile {
        let spec: FileGrant = try await cloud.request(.translation, "uploads/" + upload.id)
        guard spec.sha256 == upload.sha256, spec.bytes == upload.bytes else { throw TranslationError.source }
        let name = upload.label ?? upload.origin ?? "PDF · \(upload.sha256.prefix(12))"
        let result = try await workspace.pdfs.download(spec, origin: .init(title: name))
        try await workspace.refreshFiles()
        return result
    }

    func download(_ kind: PDFKind, job: TranslationJob, workspace: Workspace) async throws -> PDFFile {
        let original = kind == .original
        guard !job.summary, original || (job.readable && job.available_outputs.contains(kind.rawValue)) else {
            throw TranslationError.invalid
        }
        let spec: FileGrant = try await cloud.request(.translation, "translations/\(job.id)/artifacts/" + kind.rawValue)
        guard job.source_sha256.isDigest, job.source_sha256 != String(repeating: "0", count: 64),
              !original || spec.sha256 == job.source_sha256 else { throw TranslationError.source }
        let link = job.source_match == "unconfirmed" ? nil : job.paper
        let name: String
        if let link, let paper = try? await workspace.catalog.paper(id: link) { name = paper.title }
        else { name = job.file_label ?? "PDF · " + String(job.source_sha256.prefix(12)) }
        let ranged = job.partial && !original
        let origin = PDFFile.Origin(title: name, paper: link, kind: kind, task: original ? nil : job.id,
                                    hash: job.source_sha256, first: ranged ? job.start : nil, last: ranged ? job.end : nil,
                                    review: original ? nil : job.quality)
        let count = original ? job.source_pages : job.end.map { $0 - job.start + 1 }
        let result = try await workspace.pdfs.download(spec, origin: origin, expectedPages: count)
        guard job.matchesPDF(result) else { throw PDFError.mapping }
        // The per-file grant can carry a more recent desktop position than the last sync.
        if let position = spec.position, position.sha256 == result.source, position.at > result.visited,
           let location = result.position(for: position), workspace.tracking {
            try await workspace.pdfs.progress(result, viewport: location, at: position.at)
        }
        try await workspace.refreshFiles()
        return workspace.documents.first(where: { $0.id == result.id }) ?? result
    }
}

extension Workspace {
    func storeText(_ text: TextArtifact, from job: TranslationJob, automatically: Bool = false) async throws {
        guard let id = job.paper else { throw TranslationError.source }
        let card = try await catalog.paper(id: id)
        let source = fingerprint(try card.summarySourceBytes())
        let key = fingerprint(try job.translationKeyBytes())
        let stamp = serverDate(job.updated_at).map { Int($0.timeIntervalSince1970 * 1000) } ?? now
        let record = try text.libraryRecord(for: card, job: job, sourceHash: source, key: key, created: stamp)
        if automatically {
            guard try await translations.finish(job.id, saving: record) else { return }
        } else {
            try await store.saveTranslation(record)
        }
        try await changed()
    }
}

func serverDate(_ value: String) -> Date? {
    (try? Date(value, strategy: .iso8601.time(includingFractionalSeconds: true))) ?? (try? Date(value, strategy: .iso8601))
}
