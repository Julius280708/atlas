import SwiftUI
import AppKit

/// Editable LaTeX source with syntax highlighting, line numbers and error markers.
/// No smart quotes, dashes, autocorrect or text replacement (they corrupt LaTeX).
struct LaTeXEditor: NSViewRepresentable {
    @Binding var text: String
    var errorLines: Set<Int> = []
    /// Set to a line number to scroll there and select it (a negative number only scrolls, without taking focus);
    /// reset to nil by the editor.
    @Binding var jumpToLine: Int?
    var fontSize: CGFloat = 12.5

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.hasHorizontalScroller = false
        scroll.autohidesScrollers = true
        scroll.drawsBackground = false
        let tv = NSTextView(usingTextLayoutManager: false)
        tv.autoresizingMask = [.width]
        tv.isVerticallyResizable = true
        tv.isHorizontallyResizable = false
        tv.textContainer?.widthTracksTextView = true
        tv.textContainer?.containerSize = NSSize(width: 0, height: CGFloat.greatestFiniteMagnitude)
        tv.minSize = NSSize(width: 0, height: 0)
        tv.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        tv.delegate = context.coordinator
        tv.font = .monospacedSystemFont(ofSize: fontSize, weight: .regular)
        tv.isRichText = false
        tv.importsGraphics = false
        tv.allowsUndo = true
        tv.drawsBackground = true
        tv.backgroundColor = NSColor(name: nil) { $0.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? NSColor(white: 0.13, alpha: 1) : NSColor(white: 0.995, alpha: 1) }
        tv.textContainerInset = NSSize(width: 6, height: 10)
        tv.isAutomaticQuoteSubstitutionEnabled = false
        tv.isAutomaticDashSubstitutionEnabled = false
        tv.isAutomaticTextReplacementEnabled = false
        tv.isAutomaticSpellingCorrectionEnabled = false
        tv.isAutomaticTextCompletionEnabled = false
        tv.isContinuousSpellCheckingEnabled = false
        tv.isGrammarCheckingEnabled = false
        tv.smartInsertDeleteEnabled = false
        tv.usesFindBar = true
        tv.isIncrementalSearchingEnabled = true
        tv.textColor = .labelColor
        tv.string = text
        scroll.documentView = tv
        let ruler = LineNumberRuler(textView: tv)
        scroll.verticalRulerView = ruler
        scroll.hasVerticalRuler = true
        scroll.rulersVisible = true
        context.coordinator.textView = tv
        context.coordinator.ruler = ruler
        context.coordinator.highlight()
        return scroll
    }

    func updateNSView(_ scroll: NSScrollView, context: Context) {
        let c = context.coordinator
        c.parent = self
        guard let tv = c.textView else { return }
        if tv.string != text {
            let sel = tv.selectedRanges
            tv.string = text
            let len = (text as NSString).length
            tv.selectedRanges = sel.map { r in
                let v = r.rangeValue
                return NSValue(range: NSRange(location: min(v.location, len), length: 0))
            }
            c.highlight()
        }
        if c.ruler?.errorLines != errorLines {
            c.ruler?.errorLines = errorLines
            c.ruler?.needsDisplay = true
            c.markErrors()
        }
        if let line = jumpToLine {
            DispatchQueue.main.async {
                c.jump(to: line)
                jumpToLine = nil
            }
        }
    }

    final class Coordinator: NSObject, NSTextViewDelegate {
        var parent: LaTeXEditor
        weak var textView: NSTextView?
        weak var ruler: LineNumberRuler?
        private var pending: DispatchWorkItem?

        init(_ p: LaTeXEditor) { parent = p }

        func textDidChange(_ n: Notification) {
            guard let tv = textView else { return }
            parent.text = tv.string
            ruler?.needsDisplay = true
            pending?.cancel()
            let w = DispatchWorkItem { [weak self] in self?.highlight() }
            pending = w
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.12, execute: w)
        }

        func jump(to requested: Int) {
            guard let tv = textView else { return }
            let line = abs(requested)
            let s = tv.string as NSString
            var idx = 0, current = 1
            while current < line && idx < s.length {
                let r = s.lineRange(for: NSRange(location: idx, length: 0))
                idx = NSMaxRange(r)
                current += 1
            }
            let r = s.lineRange(for: NSRange(location: min(idx, s.length), length: 0))
            if requested < 0 {
                // opening a document: show the recognised content, not the preamble. Coming from the end of the text,
                // scrollRangeToVisible puts the line at the top of the view. Done after highlighting (fonts settle).
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
                    guard let lm = tv.layoutManager, let tc = tv.textContainer, let sv = tv.enclosingScrollView else { return }
                    lm.ensureLayout(for: tc)
                    let g = lm.glyphRange(forCharacterRange: r, actualCharacterRange: nil)
                    let y = lm.boundingRect(forGlyphRange: g, in: tc).minY + tv.textContainerInset.height - 6
                    sv.contentView.scroll(to: NSPoint(x: sv.contentView.bounds.origin.x, y: max(0, y)))
                    sv.reflectScrolledClipView(sv.contentView)
                    self.ruler?.needsDisplay = true
                }
                return
            }
            tv.window?.makeFirstResponder(tv)
            tv.setSelectedRange(NSRange(location: r.location, length: max(0, r.length - 1)))
            tv.scrollRangeToVisible(r)
            tv.showFindIndicator(for: r)
        }

        func markErrors() {
            guard let tv = textView, let lm = tv.layoutManager else { return }
            let s = tv.string as NSString
            lm.removeTemporaryAttribute(.backgroundColor, forCharacterRange: NSRange(location: 0, length: s.length))
            guard !parent.errorLines.isEmpty else { return }
            var idx = 0, line = 1
            while idx < s.length {
                let r = s.lineRange(for: NSRange(location: idx, length: 0))
                if parent.errorLines.contains(line) {
                    lm.addTemporaryAttribute(.backgroundColor, value: NSColor.systemRed.withAlphaComponent(0.16), forCharacterRange: r)
                }
                idx = NSMaxRange(r)
                line += 1
            }
        }

        // MARK: highlighting
        private static let rules: [(NSRegularExpression, NSColor, Bool)] = {
            func re(_ p: String) -> NSRegularExpression { try! NSRegularExpression(pattern: p, options: [.anchorsMatchLines]) }
            return [
                (re(#"\\[A-Za-z@]+\*?"#), NSColor(name: nil) { $0.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? NSColor(red: 0.88, green: 0.56, blue: 0.43, alpha: 1) : NSColor(red: 0.61, green: 0.25, blue: 0.14, alpha: 1) }, false),
                (re(#"\\(begin|end)\{[^}]*\}"#), NSColor.systemBlue, true),
                (re(#"\$[^$\n]*\$|\\\[|\\\]"#), NSColor(name: nil) { $0.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? NSColor(red: 0.53, green: 0.77, blue: 0.59, alpha: 1) : NSColor(red: 0.18, green: 0.45, blue: 0.27, alpha: 1) }, false),
                (re(#"[{}]"#), NSColor.secondaryLabelColor, false),
                (re(#"(?<!\\)%.*$"#), NSColor.tertiaryLabelColor, false),
            ]
        }()
        private static let review = try! NSRegularExpression(pattern: #"\\unsicher(\[[^\]\n]*\])?\{[^{}\n]*\}|\\unleserlich|\\pruefen\{[^{}\n]*\}"#)

        func highlight() {
            guard let tv = textView, let storage = tv.textStorage else { return }
            let s = tv.string
            let ns = s as NSString
            let full = NSRange(location: 0, length: ns.length)
            let base = NSFont.monospacedSystemFont(ofSize: parent.fontSize, weight: .regular)
            let bold = NSFont.monospacedSystemFont(ofSize: parent.fontSize, weight: .semibold)
            storage.beginEditing()
            storage.setAttributes([.font: base, .foregroundColor: NSColor.labelColor], range: full)
            for (re, color, isBold) in Self.rules {
                re.enumerateMatches(in: s, range: full) { m, _, _ in
                    guard let r = m?.range else { return }
                    storage.addAttribute(.foregroundColor, value: color, range: r)
                    if isBold { storage.addAttribute(.font, value: bold, range: r) }
                }
            }
            Self.review.enumerateMatches(in: s, range: full) { m, _, _ in
                guard let r = m?.range else { return }
                storage.addAttribute(.backgroundColor, value: NSColor.systemOrange.withAlphaComponent(0.22), range: r)
            }
            storage.endEditing()
            markErrors()
        }
    }
}

/// Line numbers in the gutter; lines with compiler errors get a red marker.
final class LineNumberRuler: NSRulerView {
    weak var textView: NSTextView?
    var errorLines: Set<Int> = []

    init(textView: NSTextView) {
        self.textView = textView
        super.init(scrollView: textView.enclosingScrollView, orientation: .verticalRuler)
        ruleThickness = 42
        clientView = textView
        NotificationCenter.default.addObserver(self, selector: #selector(redraw), name: NSView.boundsDidChangeNotification, object: nil)
    }

    required init(coder: NSCoder) { fatalError() }

    @objc private func redraw() { needsDisplay = true }

    override func drawHashMarksAndLabels(in rect: NSRect) {
        guard let tv = textView, let lm = tv.layoutManager, let tc = tv.textContainer else { return }
        NSBezierPath(rect: bounds).setClip()          // never draw numbers outside the gutter (over the header)
        NSColor.windowBackgroundColor.withAlphaComponent(0.6).setFill()
        rect.fill()
        guard lm.numberOfGlyphs > 0 else { return }
        let s = tv.string as NSString
        let visible = tv.visibleRect
        let glyphs = lm.glyphRange(forBoundingRect: visible, in: tc)
        let chars = lm.characterRange(forGlyphRange: glyphs, actualGlyphRange: nil)
        // line number of the first visible character
        var line = 1
        var i = 0
        while i < chars.location {
            let r = s.lineRange(for: NSRange(location: i, length: 0))
            i = NSMaxRange(r)
            if i <= chars.location { line += 1 }
        }
        let attrs: [NSAttributedString.Key: Any] = [.font: NSFont.monospacedDigitSystemFont(ofSize: 10, weight: .regular),
                                                    .foregroundColor: NSColor.tertiaryLabelColor]
        let errAttrs: [NSAttributedString.Key: Any] = [.font: NSFont.monospacedDigitSystemFont(ofSize: 10, weight: .bold),
                                                       .foregroundColor: NSColor.systemRed]
        var idx = chars.location
        let end = NSMaxRange(chars)
        let inset = tv.textContainerInset.height
        while idx <= end && idx <= s.length {
            let r = s.lineRange(for: NSRange(location: min(idx, s.length), length: 0))
            let g = lm.glyphRange(forCharacterRange: NSRange(location: r.location, length: max(1, min(r.length, 1))), actualCharacterRange: nil)
            let lineRect = lm.lineFragmentRect(forGlyphAt: min(g.location, lm.numberOfGlyphs - 1), effectiveRange: nil)
            let y = lineRect.minY + inset - visible.minY
            if y + lineRect.height < 0 || y > bounds.height {
                if NSMaxRange(r) <= idx { break }
                idx = NSMaxRange(r); line += 1
                if idx >= s.length { break }
                continue
            }
            let label = "\(line)" as NSString
            let isErr = errorLines.contains(line)
            let a = isErr ? errAttrs : attrs
            let size = label.size(withAttributes: a)
            if isErr {
                NSColor.systemRed.setFill()
                NSBezierPath(ovalIn: NSRect(x: 4, y: y + (lineRect.height - 6) / 2, width: 6, height: 6)).fill()
            }
            label.draw(at: NSPoint(x: ruleThickness - size.width - 6, y: y + (lineRect.height - size.height) / 2), withAttributes: a)
            if NSMaxRange(r) <= idx { break }
            idx = NSMaxRange(r)
            line += 1
            if idx >= s.length { break }
        }
    }
}
