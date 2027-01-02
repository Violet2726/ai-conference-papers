// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "PapersCore",
    platforms: [.iOS("26.0"), .macOS(.v15)],
    products: [.library(name: "PapersCore", targets: ["PapersCore"])],
    targets: [
        .systemLibrary(name: "CPlatform"),
        .target(name: "PapersCore", dependencies: ["CPlatform"],
                linkerSettings: [.linkedLibrary("crypto", .when(platforms: [.linux]))]),
        .testTarget(name: "PapersCoreTests", dependencies: ["PapersCore", "CPlatform"])
    ]
)
