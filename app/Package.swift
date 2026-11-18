// swift-tools-version:5.10
import PackageDescription

let package = Package(
    name: "ATLAS",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(
            name: "ATLAS",
            path: "Sources/ATLAS",
            resources: [.copy("Resources/web")]
        ),
        .executableTarget(
            name: "atlas-vision",
            path: "Sources/AtlasVision"
        ),
        .testTarget(
            name: "ATLASTests",
            dependencies: ["ATLAS"],
            path: "Tests/ATLASTests",
            resources: [.copy("Fixtures")]
        ),
    ]
)
