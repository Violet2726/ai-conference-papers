import SwiftUI
import PapersCore

/// Top-of-viewport tracking stays out of SwiftUI's render graph. Only the
/// final reading location after a user scroll is submitted to the library.
@MainActor
final class ArticleScroll {
    var layout = ArticleLayout()
    var top: Double = 0
    var pending: LibraryEntry.Position?
    var interacted = false
    var dirty = false

    func begin() {
        interacted = true
        pending = nil
        dirty = true
    }

    func restore(_ section: ArticleLayout.Section, frame: CGRect, snapshot: String, position: inout ScrollPosition) {
        layout.locate(section, top: frame.minY, height: frame.height)
        guard !interacted, let point = pending, point.section == section.rawValue,
              let y = layout.offset(for: point, snapshot: snapshot) else { return }
        pending = nil
        if y > 1 { position.scrollTo(y: y) }
    }

    func flush(card: Paper, workspace: Workspace) {
        guard dirty, workspace.tracking, let point = layout.capture(top: top, snapshot: workspace.pin, at: workspace.now)
        else { return }
        dirty = false
        Task {
            do {
                if try await workspace.store.savePosition(point, for: card.id) { try await workspace.changed() }
            } catch { workspace.handle(error) }
        }
    }
}
