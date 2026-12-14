// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "OpenDiveHost",
    platforms: [
        .macOS(.v14)
    ],
    products: [
        .executable(name: "opendive-host", targets: ["OpenDiveHost"])
    ],
    targets: [
        .executableTarget(
            name: "OpenDiveHost",
            path: "Sources/OpenDiveHost",
            linkerSettings: [
                .linkedFramework("AppKit"),
                .linkedFramework("ApplicationServices"),
                .linkedFramework("AVFoundation"),
                .linkedFramework("CoreGraphics"),
                .linkedFramework("CoreMedia"),
                .linkedFramework("CoreVideo"),
                .linkedFramework("ImageIO"),
                .linkedFramework("ScreenCaptureKit"),
                .linkedFramework("Speech"),
                .linkedFramework("UniformTypeIdentifiers"),
                .linkedFramework("VideoToolbox")
            ]
        )
    ]
)
