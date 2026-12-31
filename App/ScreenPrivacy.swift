import UIKit

/// Present above the navigation stack, PDF reader and all modal forms before
/// UIKit takes its app-switcher snapshot. No private view is copied or blurred.
@MainActor
final class ScreenPrivacy {
    private weak var cover: UIView?

    func conceal(_ scene: UIScene?) {
        guard cover == nil, let window = (scene as? UIWindowScene)?.keyWindow else { return }
        let surface = UIView(frame: window.bounds)
        surface.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        surface.isUserInteractionEnabled = false
        surface.accessibilityElementsHidden = true
        surface.backgroundColor = .systemBackground
        let mark = UIImageView(image: UIImage(systemName: "books.vertical", withConfiguration:
            UIImage.SymbolConfiguration(pointSize: 34, weight: .medium)))
        mark.tintColor = .secondaryLabel
        mark.translatesAutoresizingMaskIntoConstraints = false
        surface.addSubview(mark)
        NSLayoutConstraint.activate([
            mark.centerXAnchor.constraint(equalTo: surface.centerXAnchor),
            mark.centerYAnchor.constraint(equalTo: surface.centerYAnchor)
        ])
        window.addSubview(surface)
        cover = surface
    }

    func reveal() {
        cover?.removeFromSuperview()
        cover = nil
    }
}
