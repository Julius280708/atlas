import SwiftUI
import PDFKit

/// Controls a PDFView from SwiftUI (page navigation, zoom) and keeps the reading position when the PDF is replaced
/// after a recompilation.
@MainActor
@Observable
final class PDFController {
    weak var view: PDFView?
    var pageIndex = 0
    var pageCount = 0
    var scalePercent = 100

    func go(_ delta: Int) {
        guard let v = view, let doc = v.document else { return }
        let i = max(0, min(doc.pageCount - 1, pageIndex + delta))
        if let p = doc.page(at: i) { v.go(to: p) }
    }

    func zoom(_ factor: CGFloat) {
        guard let v = view else { return }
        v.autoScales = false
        v.scaleFactor = max(0.25, min(5, v.scaleFactor * factor))
        update()
    }

    func fit() {
        guard let v = view else { return }
        v.autoScales = true
        update()
    }

    func update() {
        guard let v = view, let doc = v.document else { pageCount = 0; return }
        pageCount = doc.pageCount
        if let p = v.currentPage { pageIndex = doc.index(for: p) }
        scalePercent = Int((v.scaleFactor * 100).rounded())
    }
}

struct PDFKitView: NSViewRepresentable {
    let data: Data?
    let controller: PDFController

    func makeNSView(context: Context) -> PDFView {
        let v = PDFView()
        v.autoScales = true
        v.displayMode = .singlePageContinuous
        v.displaysPageBreaks = true
        v.backgroundColor = NSColor(name: nil) { $0.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? NSColor(white: 0.16, alpha: 1) : NSColor(white: 0.9, alpha: 1) }
        controller.view = v
        NotificationCenter.default.addObserver(forName: .PDFViewPageChanged, object: v, queue: .main) { _ in
            MainActor.assumeIsolated { controller.update() }
        }
        NotificationCenter.default.addObserver(forName: .PDFViewScaleChanged, object: v, queue: .main) { _ in
            MainActor.assumeIsolated { controller.update() }
        }
        load(v, context: context)
        return v
    }

    func updateNSView(_ v: PDFView, context: Context) {
        controller.view = v
        load(v, context: context)
    }

    func makeCoordinator() -> Coordinator { Coordinator() }
    final class Coordinator { var lastData: Data? }

    private func load(_ v: PDFView, context: Context) {
        guard data != context.coordinator.lastData else { return }
        context.coordinator.lastData = data
        let keepPage = v.currentPage.flatMap { p in v.document?.index(for: p) } ?? 0
        let keepScale = v.autoScales ? nil : v.scaleFactor
        guard let data, let doc = PDFDocument(data: data) else { v.document = nil; controller.update(); return }
        v.document = doc
        if let s = keepScale { v.autoScales = false; v.scaleFactor = s }
        if let p = doc.page(at: min(keepPage, doc.pageCount - 1)) { v.go(to: p) }
        controller.update()
    }
}

struct PDFPane: View {
    let data: Data?
    var placeholder: String = "Noch kein PDF"
    @State private var controller = PDFController()

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Button { controller.go(-1) } label: { Image(systemName: "chevron.up") }
                    .help("Vorherige Seite").disabled(controller.pageIndex <= 0)
                Button { controller.go(1) } label: { Image(systemName: "chevron.down") }
                    .help("Nächste Seite").disabled(controller.pageIndex >= controller.pageCount - 1)
                Text(controller.pageCount > 0 ? "Seite \(controller.pageIndex + 1) von \(controller.pageCount)" : "–").lineLimit(1).fixedSize()
                    .font(Theme.caption.monospacedDigit()).foregroundStyle(Theme.ink2)
                Spacer()
                Button { controller.zoom(1 / 1.2) } label: { Image(systemName: "minus.magnifyingglass") }.help("Verkleinern")
                Text("\(controller.scalePercent) %").font(Theme.caption.monospacedDigit()).foregroundStyle(Theme.ink2).frame(minWidth: 44)
                Button { controller.zoom(1.2) } label: { Image(systemName: "plus.magnifyingglass") }.help("Vergrößern")
                Button { controller.fit() } label: { Image(systemName: "arrow.up.left.and.down.right.magnifyingglass") }.help("Auf Breite einpassen")
            }
            .buttonStyle(.borderless)
            .padding(.horizontal, 10).padding(.vertical, 6)
            .background(.bar)
            Divider()
            if data != nil {
                PDFKitView(data: data, controller: controller)
            } else {
                Text(placeholder).font(Theme.body).foregroundStyle(Theme.ink3).frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
    }
}
