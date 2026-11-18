import SwiftUI
import AppKit

/// ATLAS design tokens. Warm paper neutrals, ink text, a single restrained
/// sienna accent. Typography pairs SF Pro (interface) with New York (reading).
enum Theme {
    static let canvas = Color.dynamic(light: 0xFAF8F4, dark: 0x1E1D1B)
    static let surface = Color.dynamic(light: 0xFFFFFF, dark: 0x262523)
    static let surfaceSunken = Color.dynamic(light: 0xF3F0EA, dark: 0x2B2A27)
    static let separator = Color.dynamic(light: 0xE3DED5, dark: 0x3A3835)
    static let ink = Color.dynamic(light: 0x1F1D1A, dark: 0xECE8E1)
    static let ink2 = Color.dynamic(light: 0x6A655D, dark: 0xA39D93)
    static let ink3 = Color.dynamic(light: 0x9A948A, dark: 0x77726A)
    static let accent = Color.dynamic(light: 0x9C3F24, dark: 0xE08A68)
    static let accentSoft = Color.dynamic(light: 0xF4E6DF, dark: 0x3A2A23)
    static let good = Color.dynamic(light: 0x3F7A4D, dark: 0x86C496)
    static let caution = Color.dynamic(light: 0xA8741A, dark: 0xE3B661)
    static let bad = Color.dynamic(light: 0xA63A32, dark: 0xE38078)
    static let info = Color.dynamic(light: 0x3E6688, dark: 0x8DB2D3)

    // Typography
    static func display(_ size: CGFloat = 32) -> Font { .system(size: size, weight: .semibold, design: .serif) }
    static func title(_ size: CGFloat = 22) -> Font { .system(size: size, weight: .semibold, design: .serif) }
    static let heading = Font.system(size: 15, weight: .semibold)
    static let body = Font.system(size: 13)
    static let reading = Font.system(size: 15, design: .serif)
    static let caption = Font.system(size: 11)
    static let mono = Font.system(size: 12, design: .monospaced)
    static let eyebrow = Font.system(size: 11, weight: .semibold)

    // Layout
    static let pagePadding: CGFloat = 32
    static let contentMaxWidth: CGFloat = 860
    static let radius: CGFloat = 8
}

extension Color {
    static func dynamic(light: UInt32, dark: UInt32) -> Color {
        Color(nsColor: NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            return NSColor(hex: isDark ? dark : light)
        })
    }
}

extension NSColor {
    convenience init(hex: UInt32, alpha: CGFloat = 1) {
        self.init(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255,
                  green: CGFloat((hex >> 8) & 0xFF) / 255,
                  blue: CGFloat(hex & 0xFF) / 255,
                  alpha: alpha)
    }
    var hexString: String {
        guard let c = usingColorSpace(.sRGB) else { return "#000000" }
        return String(format: "#%02X%02X%02X", Int(c.redComponent * 255), Int(c.greenComponent * 255), Int(c.blueComponent * 255))
    }
}

// MARK: - Reusable styles

struct SectionLabel: View {
    let text: String
    var body: some View {
        Text(text.uppercased())
            .font(Theme.eyebrow)
            .kerning(0.6)
            .foregroundStyle(Theme.ink3)
    }
}

/// A quiet grouped container: hairline border, no heavy shadow.
struct Panel<Content: View>: View {
    var padding: CGFloat = 16
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 0) { content }
            .padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.radius, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Theme.radius, style: .continuous).strokeBorder(Theme.separator, lineWidth: 0.5))
    }
}

struct Tag: View {
    let text: String
    var color: Color = Theme.ink2
    var body: some View {
        Text(text)
            .font(.system(size: 10.5, weight: .medium))
            .foregroundStyle(color)
            .lineLimit(2)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(color.opacity(0.10), in: RoundedRectangle(cornerRadius: 4, style: .continuous))
    }
}

struct EmptyState: View {
    let symbol: String
    let title: String
    let message: String
    var action: (label: String, run: () -> Void)? = nil

    var body: some View {
        VStack(spacing: 10) {
            Image(systemName: symbol)
                .font(.system(size: 30, weight: .light))
                .foregroundStyle(Theme.ink3)
            Text(title).font(Theme.title(18)).foregroundStyle(Theme.ink)
            Text(message)
                .font(Theme.body)
                .foregroundStyle(Theme.ink2)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 360)
            if let action {
                Button(action.label, action: action.run)
                    .buttonStyle(.borderedProminent)
                    .tint(Theme.accent)
                    .padding(.top, 4)
            }
        }
        .padding(40)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

struct ErrorBanner: View {
    let message: String
    var retry: (() -> Void)? = nil
    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Theme.caution)
            Text(message).font(Theme.body).foregroundStyle(Theme.ink).textSelection(.enabled)
            Spacer()
            if let retry { Button("Try Again", action: retry).controlSize(.small) }
        }
        .padding(10)
        .background(Theme.caution.opacity(0.10), in: RoundedRectangle(cornerRadius: 6))
    }
}

struct ProgressLine: View {
    let label: String
    var value: Double? = nil
    var body: some View {
        HStack(spacing: 10) {
            if let value {
                ProgressView(value: value).progressViewStyle(.linear).frame(width: 140).tint(Theme.accent)
            } else {
                ProgressView().controlSize(.small)
            }
            Text(label).font(Theme.body).foregroundStyle(Theme.ink2)
        }
    }
}

/// Page scaffold used by every section: readable width, generous margins.
struct Page<Content: View>: View {
    var maxWidth: CGFloat = Theme.contentMaxWidth
    @ViewBuilder var content: Content
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) { content }
                .frame(maxWidth: maxWidth, alignment: .leading)
                .padding(.horizontal, Theme.pagePadding)
                .padding(.vertical, 28)
                .frame(maxWidth: .infinity)
        }
        .background(Theme.canvas)
    }
}

extension View {
    func hairlineDivider() -> some View {
        overlay(alignment: .bottom) { Rectangle().fill(Theme.separator).frame(height: 0.5) }
    }
}

func difficultyColor(_ d: String?) -> Color {
    switch (d ?? "").lowercased() {
    case "foundation", "introductory", "beginner", "easy": return Theme.good
    case "intermediate", "medium": return Theme.caution
    case "advanced", "hard", "difficult", "graduate": return Theme.bad
    default: return Theme.ink2
    }
}
