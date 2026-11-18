import SwiftUI
import WebKit

/// Renders ATLAS markdown (with LaTeX math and provenance blocks) using the
/// bundled, offline KaTeX + marked. Sizes itself to its content.
struct RichText: View {
    enum Style: String { case reading = "", ui = "ui", caption = "caption" }
    let markdown: String
    var style: Style = .reading
    @State private var height: CGFloat = 20

    init(markdown: String, ui: Bool = false) {
        self.markdown = markdown
        self.style = ui ? .ui : .reading
    }

    init(markdown: String, style: Style) {
        self.markdown = markdown
        self.style = style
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

        init(_ p: MarkdownWebView) { parent = p }

        func render() {
            guard ready, let wv = webView else { return }
            let key = parent.markdown + "|" + parent.mode
            guard key != lastRendered else { return }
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
                    let new = CGFloat(max(h, 16))
                    if abs(new - parent.height) > 1 {
                        DispatchQueue.main.async { self.parent.height = new }
                    }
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
