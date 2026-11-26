import SwiftUI
import WebKit

/// Renders ATLAS markdown (with LaTeX math and provenance blocks) using the
/// bundled, offline KaTeX + marked. Sizes itself to its content.
struct RichText: View {
    enum Style: String { case reading = "", ui = "ui", caption = "caption" }
    let markdown: String
    var style: Style = .reading
    @State private var height: CGFloat

    init(markdown: String, ui: Bool = false) {
        self.markdown = markdown
        self.style = ui ? .ui : .reading
        _height = State(initialValue: RenderedHeights.height(markdown, ui ? Style.ui.rawValue : Style.reading.rawValue) ?? 20)
    }

    init(markdown: String, style: Style) {
        self.markdown = markdown
        self.style = style
        _height = State(initialValue: RenderedHeights.height(markdown, style.rawValue) ?? 20)
    }

    var body: some View {
        MarkdownWebView(markdown: markdown, mode: style.rawValue, height: $height)
            .frame(height: height)
            .frame(maxWidth: .infinity)
    }
}

private final class WebPool {
    static let resourceDir: URL = {
        // In the packaged .app the SwiftPM resource bundle lives in Contents/Resources.
        if let res = Bundle.main.resourceURL?.appendingPathComponent("ATLAS_ATLAS.bundle"),
           let b = Bundle(url: res), let u = b.url(forResource: "web", withExtension: nil) {
            return u
        }
        return Bundle.module.url(forResource: "web", withExtension: nil)!
    }()
}

/// Heights already measured for a text: a new view of the same text (e.g. the finished answer that replaces the
/// live, streaming one) starts at its real height — otherwise it starts small and the surrounding scroll view jumps.
@MainActor enum RenderedHeights {
    private static var cache: [String: CGFloat] = [:]
    static func height(_ markdown: String, _ mode: String) -> CGFloat? { cache[mode + "|" + markdown] }
    static func store(_ markdown: String, _ mode: String, _ h: CGFloat) {
        if cache.count > 400 { cache.removeAll() }
        cache[mode + "|" + markdown] = h
    }
}

struct MarkdownWebView: NSViewRepresentable {
    let markdown: String
    let mode: String
    @Binding var height: CGFloat

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        let ucc = WKUserContentController()
        ucc.add(context.coordinator, name: "height")
        ucc.add(context.coordinator, name: "ready")
        ucc.add(context.coordinator, name: "link")
        cfg.userContentController = ucc
        let wv = NonScrollingWebView(frame: .zero, configuration: cfg)
        wv.setValue(false, forKey: "drawsBackground")
        wv.navigationDelegate = context.coordinator
        context.coordinator.webView = wv
        let dir = WebPool.resourceDir
        wv.loadFileURL(dir.appendingPathComponent("render.html"), allowingReadAccessTo: dir)
        return wv
    }

    func updateNSView(_ nsView: WKWebView, context: Context) {
        context.coordinator.parent = self
        context.coordinator.render()
    }

    final class Coordinator: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
        var parent: MarkdownWebView
        weak var webView: WKWebView?
        var ready = false
        var lastRendered: String?
        var growOnly = false

        init(_ p: MarkdownWebView) { parent = p }

        func render() {
            guard ready, let wv = webView else { return }
            let key = parent.markdown + "|" + parent.mode
            guard key != lastRendered else { return }
            // text that only grew (a streaming answer): its height must not drop while it re-renders — a temporary
            // drop made the enclosing scroll view clamp to the end and follow the text
            let previous = lastRendered.map { String($0.dropLast(parent.mode.count + 1)) }
            growOnly = previous.map { !$0.isEmpty && parent.markdown.hasPrefix($0) } ?? false
            lastRendered = key
            let data = try! JSONSerialization.data(withJSONObject: [parent.markdown, parent.mode])
            let args = String(data: data, encoding: .utf8)!
            wv.evaluateJavaScript("atlasRender(...\(args))")
        }

        func userContentController(_ ucc: WKUserContentController, didReceive message: WKScriptMessage) {
            switch message.name {
            case "ready":
                ready = true
                render()
            case "height":
                if let h = message.body as? Double {
                    var new = CGFloat(max(h, 16))
                    if growOnly { new = max(new, parent.height) }
                    let md = parent.markdown, mode = parent.mode
                    if abs(new - parent.height) > 1 {
                        DispatchQueue.main.async { self.parent.height = new }
                    }
                    DispatchQueue.main.async { RenderedHeights.store(md, mode, new) }
                }
            case "link":
                if let s = message.body as? String, let url = URL(string: s) { NSWorkspace.shared.open(url) }
            default: break
            }
        }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            if action.navigationType == .linkActivated, let url = action.request.url {
                NSWorkspace.shared.open(url)
                decisionHandler(.cancel)
            } else {
                decisionHandler(.allow)
            }
        }
    }
}

/// Lets the enclosing SwiftUI ScrollView handle scrolling.
final class NonScrollingWebView: WKWebView {
    override func scrollWheel(with event: NSEvent) {
        nextResponder?.scrollWheel(with: event)
    }
}
