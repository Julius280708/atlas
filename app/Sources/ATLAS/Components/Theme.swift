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
            if let retry { Button("Erneut versuchen", action: retry).controlSize(.small) }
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
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 0) { content }
                    .frame(maxWidth: maxWidth, alignment: .leading)
                    .padding(.horizontal, Theme.pagePadding)
                    .padding(.vertical, 28)
                    .frame(maxWidth: .infinity)
            }
            // used by the non-intrusive inspection mode ("scroll/<anchor>") to reach sections without input events
            .onReceive(NotificationCenter.default.publisher(for: Notification.Name("atlasScrollTo"))) { n in
                if let id = n.object as? String { withAnimation { proxy.scrollTo(id, anchor: .top) } }
            }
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

/// Text link in the ATLAS accent (system links are blue, which clashes with the palette).
struct AtlasLinkStyle: ButtonStyle {
    var color: Color = Theme.accent
    func makeBody(configuration: Configuration) -> some View {
        AtlasLinkLabel(configuration: configuration, color: color)
    }

    private struct AtlasLinkLabel: View {
        let configuration: ButtonStyleConfiguration
        let color: Color
        @State private var hovering = false
        var body: some View {
            configuration.label
                .foregroundStyle(color.opacity(configuration.isPressed ? 0.6 : 1))
                .underline(hovering)
                .onHover { h in
                    hovering = h
                    if h { NSCursor.pointingHand.push() } else { NSCursor.pop() }
                }
        }
    }
}

extension ButtonStyle where Self == AtlasLinkStyle {
    static var atlasLink: AtlasLinkStyle { AtlasLinkStyle() }
    static var atlasQuietLink: AtlasLinkStyle { AtlasLinkStyle(color: Theme.ink2) }
}

/// Row selection drawn in the ATLAS palette (native List selection follows the system accent colour).
struct SelectableRowModifier: ViewModifier {
    let selected: Bool
    let action: () -> Void
    @State private var hovering = false
    func body(content: Content) -> some View {
        content
            .padding(.horizontal, 8).padding(.vertical, 3)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(selected ? Theme.accentSoft : (hovering ? Theme.ink.opacity(0.04) : .clear),
                        in: RoundedRectangle(cornerRadius: 6, style: .continuous))
            .contentShape(Rectangle())
            .onTapGesture(perform: action)
            .onHover { hovering = $0 }
            .listRowInsets(EdgeInsets(top: 1, leading: 6, bottom: 1, trailing: 6))
            .listRowSeparator(.hidden)
            .listRowBackground(Color.clear)
            .accessibilityAddTraits(selected ? [.isSelected, .isButton] : .isButton)
    }
}

extension View {
    func selectableRow(selected: Bool, action: @escaping () -> Void) -> some View {
        modifier(SelectableRowModifier(selected: selected, action: action))
    }
}

/// External link in the ATLAS accent colour (SwiftUI's Link always uses the system link blue on macOS).
struct AtlasLink<L: View>: View {
    let destination: URL
    let label: L
    init(destination: URL, @ViewBuilder label: () -> L) {
        self.destination = destination
        self.label = label()
    }
    var body: some View {
        Button { NSWorkspace.shared.open(destination) } label: { label }
            .buttonStyle(.atlasLink)
            .help(destination.absoluteString)
    }
}

extension AtlasLink where L == Text {
    init(_ title: String, destination: URL) {
        self.init(destination: destination) { Text(title) }
    }
}


/// Progress of a background job, without invented percentages: a determinate bar only when the job reports
/// real counts (page 3 of 12), otherwise an activity indicator; always the current step and its elapsed time.
struct JobProgress: View {
    let job: Job
    var fallback: String = "Arbeitet…"
    /// narrow places (the Notizbuch sidebar): bar and count on one line, the step below — side by side the step
    /// was squeezed to "Wird / für…" and the count to "1 von / 4" (V8.1.3)
    var compact = false

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { ctx in
            if compact {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 8) {
                        if let steps = job.steps, steps > 0, let step = job.step {
                            ProgressView(value: Double(min(step, steps)), total: Double(steps)).progressViewStyle(.linear).tint(Theme.accent)
                            Text(countLabel(step, steps)).font(Theme.caption.monospacedDigit()).foregroundStyle(Theme.ink3).fixedSize()
                        } else {
                            ProgressView().controlSize(.small)
                            Spacer(minLength: 0)
                        }
                        if let e = elapsed(at: ctx.date) { Text(e).font(Theme.caption.monospacedDigit()).foregroundStyle(Theme.ink3).fixedSize() }
                    }
                    Text(job.message ?? fallback).font(Theme.caption).foregroundStyle(Theme.ink2).lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
                }
            } else {
            HStack(spacing: 10) {
                if let steps = job.steps, steps > 0, let step = job.step {
                    ProgressView(value: Double(min(step, steps)), total: Double(steps)).progressViewStyle(.linear)
                        .frame(width: 120).tint(Theme.accent)
                    Text(countLabel(step, steps)).font(Theme.caption.monospacedDigit()).foregroundStyle(Theme.ink3)
                } else {
                    ProgressView().controlSize(.small)
                }
                Text(job.message ?? fallback).font(Theme.body).foregroundStyle(Theme.ink2).lineLimit(2)
                if let e = elapsed(at: ctx.date) { Text(e).font(Theme.caption.monospacedDigit()).foregroundStyle(Theme.ink3) }
            }
            }
        }
    }

    private func countLabel(_ step: Int, _ steps: Int) -> String {
        steps > 50 ? "\(step.formatted()) / \(steps.formatted())" : "\(min(step + 1, steps)) von \(steps)"
    }

    private func elapsed(at now: Date) -> String? {
        guard let d = Fmt.date(job.stageStartedAt) else { return nil }
        let s = Int(now.timeIntervalSince(d))
        guard s >= 3 else { return nil }
        return s < 60 ? "\(s) s" : "\(s / 60) min \(s % 60) s"
    }
}
