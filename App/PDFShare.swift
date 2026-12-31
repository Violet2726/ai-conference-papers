import CoreTransferable
import SwiftUI
import UniformTypeIdentifiers
import PapersCore

private struct SharedPDF: Transferable {
    let url: URL
    let name: String

    static var transferRepresentation: some TransferRepresentation {
        FileRepresentation(exportedContentType: .pdf) { (item: SharedPDF) in
            SentTransferredFile(item.url)
        }
        .suggestedFileName { $0.name }
    }
}

struct PDFShare: View {
    let file: PDFFile
    let url: URL

    private var filename: String {
        var name = String()
        let title = file.origin.title
        let body = title.lowercased().hasSuffix(".pdf") ? title.dropLast(4) : title[...]
        var size = 0
        for character in body {
            let keep = character.isLetter || character.isNumber || "+-=_()".contains(character)
            if !keep && (name.isEmpty || name.last == " ") { continue }
            let piece = keep ? String(character) : " "
            size += piece.utf8.count
            if size > 132 { break }
            name += piece
        }
        if name.last == " " { name.removeLast() }
        if name.isEmpty { name = "Paper" }
        name += " - " + file.origin.kind.label
        if file.origin.first != nil { name += " p\(file.start)-\(file.end)" }
        return name + ".pdf"
    }

    var body: some View {
        let document = SharedPDF(url: url, name: filename)
        ShareLink(item: document, preview: SharePreview(document.name, image: Image(systemName: "doc.richtext"))) {
            Label("分享 PDF", systemImage: "square.and.arrow.up")
        }
    }
}
