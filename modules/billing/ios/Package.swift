// swift-tools-version: 5.9
import PackageDescription

// Test harness for the account client that is compiled directly into both iOS app targets.
let package = Package(
    name: "AccountAuth",
    platforms: [.iOS(.v16), .macOS(.v13)],
    targets: [
        .target(name: "AccountAuth", path: ".", exclude: ["Tests", "StoreBilling.swift", "AIChat.swift"],
                sources: ["AccountAuth.swift", "AccountManagement.swift"]),
        .testTarget(name: "AccountAuthTests", dependencies: ["AccountAuth"], path: "Tests/AccountAuthTests"),
    ]
)
