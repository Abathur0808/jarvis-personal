// swift-tools-version: 6.0
import PackageDescription
let package = Package(
    name: "JarvisMobile",
    platforms: [.iOS(.v17)],
    products: [.library(name: "JarvisMobile", targets: ["JarvisMobile"])],
    targets: [.target(name: "JarvisMobile", resources: [.copy("Web")])]
)
