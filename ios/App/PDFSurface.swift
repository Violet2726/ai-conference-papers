import PDFKit
import SwiftUI
import PapersCore

/// Report what PDFKit actually displays, independent of the requested
/// destination in the navigation bar. Keep the document's accessible children.
final class ReadingPDFView: PDFView {
    override var accessibilityValue: String? {
        get {
            guard let document, !bounds.isEmpty,
                  let center = page(for: CGPoint(x: bounds.midX, y: bounds.midY), nearest: true),
                  visiblePages.contains(center) else { return super.accessibilityValue }
            let index = document.index(for: center)
            guard index >= 0, index < document.pageCount else { return super.accessibilityValue }
            return "当前可见第 \(index + 1) 页"
        }
        set { super.accessibilityValue = newValue }
    }
}

struct PDFSurface: UIViewControllerRepresentable {
    let session: ReadingSession

    func makeUIViewController(context: Context) -> Controller {
        let view = session.view
        view.delegate = context.coordinator
        let pan = UIPanGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.scrolled(_:)))
        pan.cancelsTouchesInView = false
        pan.delegate = context.coordinator
        view.addGestureRecognizer(pan)
        let tap = UITapGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.tapped))
        tap.cancelsTouchesInView = false
        tap.delegate = context.coordinator
        view.addGestureRecognizer(tap)
        return Controller(session)
    }

    func updateUIViewController(_ controller: Controller, context: Context) {}

    /// PDFKit can still lay out page one after SwiftUI has proposed the
    /// final width. Restore after presentation, not from updateUIView.
    final class Controller: UIViewController {
        let session: ReadingSession
        private var appeared = false

        init(_ session: ReadingSession) {
            self.session = session
            super.init(nibName: nil, bundle: nil)
        }

        @available(*, unavailable)
        required init?(coder: NSCoder) { fatalError() }

        override func loadView() { view = session.view }

        override func viewDidAppear(_ animated: Bool) {
            super.viewDidAppear(animated)
            appeared = true
            session.resize()
        }

        override func viewDidLayoutSubviews() {
            super.viewDidLayoutSubviews()
            if appeared { session.resize() }
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator(session) }

    @MainActor final class Coordinator: NSObject, UIGestureRecognizerDelegate, @preconcurrency PDFViewDelegate {
        private let session: ReadingSession
        private var onLink = false
        private var departure: ReadingViewport?

        init(_ session: ReadingSession) { self.session = session }

        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer,
                               shouldRecognizeSimultaneouslyWith otherGestureRecognizer: UIGestureRecognizer) -> Bool { true }

        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
            guard gestureRecognizer is UITapGestureRecognizer else { return true }
            // PDFKit may go to the destination before our tap completes. Only
            // commit the saved location if this was a tap, never a scroll.
            departure = nil
            onLink = false
            let view = session.view
            let point = touch.location(in: view)
            if let page = view.page(for: point, nearest: false),
               let annotation = page.annotation(at: view.convert(point, to: page)) {
                if annotation.action is PDFActionGoTo || annotation.destination != nil {
                    departure = session.viewport()
                    onLink = true
                } else {
                    onLink = annotation.action != nil || annotation.url != nil
                }
            }
            return true
        }

        func pdfViewWillClick(onLink sender: PDFView, with url: URL) {
            guard let safe = secure(url.absoluteString), !safe.isFileURL else {
                session.issue = "此链接不使用安全的 HTTPS 地址，已阻止打开。"
                return
            }
            session.externalLink = safe
        }

        func pdfViewOpenPDF(_ sender: PDFView, forRemoteGoToAction action: PDFActionRemoteGoTo) {
            session.issue = "此链接指向另一份文件，请从书库手动打开。"
        }

        @objc func scrolled(_ pan: UIPanGestureRecognizer) {
            if pan.state == .ended || pan.state == .cancelled { session.scheduleSave(afterPan: true) }
        }

        @objc func tapped() {
            if let departure { session.followedReference(from: departure) }
            else if !onLink, session.selection == nil { session.chrome.toggle() }
            departure = nil
        }
    }
}
