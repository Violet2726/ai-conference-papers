import PDFKit
import SwiftUI
import PapersCore

struct PDFSurface: UIViewRepresentable {
    let session: ReadingSession

    func makeUIView(context: Context) -> PDFView {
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
        return view
    }

    func updateUIView(_ uiView: PDFView, context: Context) {
        DispatchQueue.main.async { session.resize() }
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
            if pan.state == .ended || pan.state == .cancelled { session.scheduleSave() }
        }

        @objc func tapped() {
            if let departure { session.followedReference(from: departure) }
            else if !onLink, session.selection == nil { session.chrome.toggle() }
            departure = nil
        }
    }
}
