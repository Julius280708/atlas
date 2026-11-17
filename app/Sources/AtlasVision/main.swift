// atlas-vision: Apple Vision text recognition (printed + handwritten) as JSON.
//
//   atlas-vision ocr <image> [--langs de-DE,en-US] [--fast]
//
// Output: {"width":..,"height":..,"lines":[{"text","confidence","box":[x,y,w,h],"alternatives":[..]}]}
// Boxes are normalised to the image, origin top-left, lines sorted in reading order.
import Foundation
import Vision
import AppKit

struct Line: Encodable {
    let text: String
    let confidence: Float
    let box: [Double]
    let alternatives: [String]
}

struct Output: Encodable {
    let width: Int
    let height: Int
    let lines: [Line]
    let languages: [String]
}

func fail(_ msg: String) -> Never {
    FileHandle.standardError.write((msg + "\n").data(using: .utf8)!)
    exit(1)
}

let args = CommandLine.arguments
guard args.count >= 3, args[1] == "ocr" else {
    fail("usage: atlas-vision ocr <image> [--langs de-DE,en-US] [--fast]")
}
let path = args[2]
var langs = ["de-DE", "en-US"]
var fast = false
var i = 3
while i < args.count {
    switch args[i] {
    case "--langs":
        i += 1
        if i < args.count { langs = args[i].split(separator: ",").map(String.init) }
    case "--fast":
        fast = true
    default: break
    }
    i += 1
}

guard let image = NSImage(contentsOfFile: path),
      let cg = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    fail("cannot read image: \(path)")
}

let request = VNRecognizeTextRequest()
request.recognitionLevel = fast ? .fast : .accurate
request.usesLanguageCorrection = true
request.automaticallyDetectsLanguage = false
let supported = (try? request.supportedRecognitionLanguages()) ?? []
let chosen = langs.filter { supported.contains($0) }
request.recognitionLanguages = chosen.isEmpty ? ["en-US"] : chosen

let handler = VNImageRequestHandler(cgImage: cg, options: [:])
do {
    try handler.perform([request])
} catch {
    fail("vision failed: \(error)")
}

var lines: [Line] = []
for obs in request.results ?? [] {
    let cands = obs.topCandidates(3)
    guard let best = cands.first else { continue }
    let b = obs.boundingBox
    lines.append(Line(
        text: best.string,
        confidence: best.confidence,
        box: [Double(b.minX), Double(1 - b.maxY), Double(b.width), Double(b.height)],
        alternatives: cands.dropFirst().map { $0.string }
    ))
}
// Reading order: group into rows by vertical position, then left-to-right.
lines.sort { a, b in
    let ay = a.box[1], by = b.box[1]
    let tol = min(a.box[3], b.box[3]) * 0.5
    if abs(ay - by) < tol { return a.box[0] < b.box[0] }
    return ay < by
}

let out = Output(width: cg.width, height: cg.height, lines: lines, languages: request.recognitionLanguages)
let enc = JSONEncoder()
enc.outputFormatting = [.withoutEscapingSlashes]
FileHandle.standardOutput.write(try! enc.encode(out))
