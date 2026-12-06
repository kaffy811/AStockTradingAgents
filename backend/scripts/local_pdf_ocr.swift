import Foundation
import Vision
import ImageIO

struct Line: Codable { let text: String; let confidence: Float; let bbox: [Double] }
struct Receipt: Codable { let engine: String; let revision: Int; let os: String; let input: String; let lines: [Line] }
guard CommandLine.arguments.count == 3 else { exit(2) }
let path = CommandLine.arguments[1]
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.recognitionLanguages = ["zh-Hans", "en-US"]
request.usesLanguageCorrection = false
request.minimumTextHeight = 0.001
request.revision = VNRecognizeTextRequestRevision3
let handler = VNImageRequestHandler(url: URL(fileURLWithPath: path), options: [:])
do {
 try handler.perform([request])
 let lines = (request.results ?? []).compactMap { observation -> Line? in
  guard let candidate = observation.topCandidates(1).first else { return nil }
  let b = observation.boundingBox
  return Line(text: candidate.string, confidence: candidate.confidence,
              bbox: [Double(b.minX), Double(1-b.maxY), Double(b.maxX), Double(1-b.minY)])
 }
 let receipt = Receipt(engine: "AppleVision", revision: request.revision,
   os: ProcessInfo.processInfo.operatingSystemVersionString, input: URL(fileURLWithPath: path).lastPathComponent, lines: lines)
 try JSONEncoder().encode(receipt).write(to: URL(fileURLWithPath: CommandLine.arguments[2]), options: .atomic)
} catch { fputs("LOCAL_OCR_FAILED\n", stderr); exit(1) }
