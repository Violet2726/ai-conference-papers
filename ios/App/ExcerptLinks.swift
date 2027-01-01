import SwiftUI
import PapersCore

/// Resolve anchors against the user's local files only. Different translations
/// or scans can refer to the same paper, so let the reader choose a candidate.
struct ExcerptLinks: View {
    @Environment(Workspace.self) private var workspace
    @Environment(\.dismiss) private var dismiss
    let paper: String
    let note: String
    let reader: ReadingSession?
    @State private var opening: Opening?

    private struct Opening: Identifiable {
        let file: PDFFile
        let quote: PDFExcerpt
        var id: String { file.id + "/" + String(quote.id) }
    }

    var body: some View {
        let files = reader.map { [$0.file] } ?? workspace.documents.filter { $0.origin.paper == paper }
        if let matches = try? PDFExcerpt.read(note, in: files) {
            if !matches.isEmpty { links(matches) }
        } else {
            Text("暂时无法定位摘录，笔记原文已保留。").foregroundStyle(.secondary)
        }
    }

    private func links(_ matches: [PDFExcerpt]) -> some View {
        Section("回到摘录原页") {
            ForEach(matches) { quote in
                let pages = quote.files
                if pages.count == 1, let file = pages.first {
                    Button { go(to: quote, in: file) } label: { passage(quote) }
                        .accessibilityIdentifier("returnExcerpt-\(quote.id)")
                } else {
                    Menu {
                        ForEach(pages) { file in
                            Button(file.origin.kind.label + " · " + file.origin.title + " · " + String(file.digest.prefix(8))) {
                                go(to: quote, in: file)
                            }
                        }
                    } label: { passage(quote) }
                }
            }
        }
        .fullScreenCover(item: $opening) { target in
            PDFReader(file: target.file, requestedPage: target.quote.page, excerpt: target.quote)
        }
    }

    private func passage(_ quote: PDFExcerpt) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Label(quote.label, systemImage: "text.page").font(.subheadline.weight(.medium))
            Text(verbatim: quote.text).font(.body).lineLimit(2).foregroundStyle(Color.primary)
        }.multilineTextAlignment(.leading)
    }

    private func go(to quote: PDFExcerpt, in file: PDFFile) {
        if let reader {
            dismiss()
            reader.locate(quote)
        } else {
            opening = Opening(file: file, quote: quote)
        }
    }
}
