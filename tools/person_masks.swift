// Local, optional preprocessing for individual, unrotated X5 sensor images.
// A new Vision request for each image prevents state leaking across lenses.
import Foundation
import Vision
import ImageIO
import UniformTypeIdentifiers
import os

// Read the whole queue at once, even for long paths. Only the worker count
// limits the number of simultaneously live images and inference results.
struct Batch: Decodable {
    let frames: [[String]]
    let width: Int
    let height: Int
    let mode: String
    let padding: Int?
    let workers: Int
    let sensors: [Mei]?
}

struct Plane {
    let width, height: Int
    var bytes: [UInt8]
}

func detect(_ handler: VNImageRequestHandler, mode: String, target: Int? = nil) throws -> Plane {
    let request = VNGeneratePersonSegmentationRequest()
    switch mode {
    case "accurate": request.qualityLevel = .accurate
    case "balanced": request.qualityLevel = .balanced
    case "fast": request.qualityLevel = .fast
    default: throw CocoaError(.coderInvalidValue)
    }
    request.outputPixelFormat = kCVPixelFormatType_OneComponent8
    try handler.perform([request])
    guard let mask = request.results?.first?.pixelBuffer else { throw CocoaError(.coderValueNotFound) }
    guard CVPixelBufferLockBaseAddress(mask, .readOnly) == kCVReturnSuccess else {
        throw CocoaError(.fileReadUnknown)
    }
    defer { CVPixelBufferUnlockBaseAddress(mask, .readOnly) }
    let mw = CVPixelBufferGetWidth(mask), mh = CVPixelBufferGetHeight(mask)
    let stride = CVPixelBufferGetBytesPerRow(mask)
    guard mw > 0, mh > 0, stride >= mw,
          let base = CVPixelBufferGetBaseAddress(mask)?.assumingMemoryBound(to: UInt8.self) else {
        throw CocoaError(.fileReadUnknown)
    }
    let w = target ?? mw, h = target ?? mh
    var out = Plane(width: w, height: h, bytes: [UInt8](repeating: 0, count: w*h))
    if mw == w && mh == h {
        out.bytes.withUnsafeMutableBufferPointer { dst in
            for y in 0..<h { dst.baseAddress!.advanced(by: y*w).update(from: base + y*stride, count: w) }
        }
    } else {
        let samples = (0..<w).map { (2*$0+1)*mw/(2*w) }
        for y in 0..<h {
            let row = (2*y+1)*mh/(2*h)*stride
            for x in 0..<w { out.bytes[y*w+x] = base[row+samples[x]] }
        }
    }
    return out
}

func writeMask(_ plane: Plane, _ output: URL, _ batch: Batch) throws {
    // Accurate can return a mask larger than the working image. If the user
    // requested a pixel radius, drop unsampled bins *before* dilation so the
    // result is exactly a square dilation of the radius-zero output.
    let width = batch.width, height = batch.height
    let w = batch.padding == nil ? plane.width : min(plane.width, width)
    let h = batch.padding == nil ? plane.height : min(plane.height, height)
    let samples = (0..<w).map { (2*$0+1)*plane.width/(2*w) }
    // Integral image of person probabilities >= 25%.
    var summed = [Int32](repeating: 0, count: (w+1)*(h+1))
    for y in 0..<h {
        var total: Int32 = 0
        let row = (2*y+1)*plane.height/(2*h)*plane.width
        for x in 0..<w {
            if plane.bytes[row+samples[x]] >= 64 { total += 1 }
            summed[(y+1)*(w+1)+x+1] = summed[y*(w+1)+x+1] + total
        }
    }
    // Preserve the original automatic margin on the segmentation grid.
    // Explicit radii are in working image pixels. Map the clipped window's
    // two ends to mask samples, so even a 1 px change has an effect.
    func bounds(_ size: Int, _ samples: Int) -> [Range<Int>] {
        let margin = max(1, Int(ceil(Double(w)*0.02)))
        func sample(_ i: Int) -> Int { (2*i+1)*samples/(2*size) }
        return (0..<size).map { i in
            if let p = batch.padding {
                return sample(max(0, i-p))..<(sample(min(size-1, i+p))+1)
            }
            let c = sample(i)
            return max(0,c-margin)..<min(samples,c+margin+1)
        }
    }
    let cols = bounds(width, w), rows = bounds(height, h)
    var bytes = [UInt8](repeating: 255, count: width*height)
    for y in 0..<height {
        let top = rows[y].lowerBound*(w+1), bottom = rows[y].upperBound*(w+1)
        for x in 0..<width {
            let left = cols[x].lowerBound, right = cols[x].upperBound
            if summed[bottom+right]-summed[top+right] > summed[bottom+left]-summed[top+left] {
                bytes[y*width+x] = 0
            }
        }
    }
    guard let data = CGDataProvider(data: Data(bytes) as CFData),
          let out = CGImage(width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 8, bytesPerRow: width,
                            space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGBitmapInfo(rawValue: 0),
                            provider: data, decode: nil, shouldInterpolate: false, intent: .defaultIntent),
          let dest = CGImageDestinationCreateWithURL(output as CFURL, UTType.png.identifier as CFString, 1, nil)
        else { throw CocoaError(.fileWriteUnknown) }
    CGImageDestinationAddImage(dest, out, nil)
    guard CGImageDestinationFinalize(dest) else { throw CocoaError(.fileWriteUnknown) }
}

func run(_ batch: Batch, _ images: URL, _ masks: URL) throws {
    let workers = min(batch.workers, batch.frames.count)
    guard (1...4).contains(workers), (0...128).contains(batch.padding ?? 0),
          batch.width == batch.height, (256...3840).contains(batch.width) else {
        throw CocoaError(.coderInvalidValue)
    }
    let x5 = batch.mode == "x5" ? try X5(batch) : nil
    @Sendable func process(_ index: Int) throws {
        let names = batch.frames[index]
        guard names.count == 2 else { throw CocoaError(.fileReadInvalidFileName) }
        // The seam pass revisits the image after native inference. Decode
        // once and release its pixels with this pair's autorelease pool.
        let decode = x5 == nil ? nil : [kCGImageSourceShouldCacheImmediately: true] as CFDictionary
        func load(_ name: String) throws -> CGImage {
            let file = images.appendingPathComponent(name)
            guard name == file.lastPathComponent,
                  let src = CGImageSourceCreateWithURL(file as CFURL, nil),
                  let image = CGImageSourceCreateImageAtIndex(src, 0, decode),
                  image.width == batch.width, image.height == batch.height else {
                throw CocoaError(.fileReadCorruptFile)
            }
            return image
        }
        let extra = try x5?.masks(for: names.map(load))
        for (j, name) in names.enumerated() {
            let dst = masks.appendingPathComponent(name)
            guard !FileManager.default.fileExists(atPath: dst.path)
                else { throw CocoaError(.fileWriteFileExists) }
            try autoreleasepool {
                let plane = try extra?[j] ?? detect(VNImageRequestHandler(cgImage: load(name), options: [:]),
                                                  mode: batch.mode)
                try writeMask(plane, dst, batch)
            }
        }
    }
    @Sendable func progress(_ completed: Int) {
        FileHandle.standardError.write(Data("Masking \(completed)/\(batch.frames.count)\n".utf8))
    }
    // Vision lazily initializes the chosen network. Concurrent first use can
    // race in macOS Vision. Complete one real inference before adding workers.
    try autoreleasepool { try process(0) }
    progress(1)
    let state = OSAllocatedUnfairLock(initialState: (done: 1, failure: Optional<String>.none))
    DispatchQueue.concurrentPerform(iterations: workers) { worker in
        for index in stride(from: worker+1, to: batch.frames.count, by: workers) {
            if state.withLock({ $0.failure != nil }) { return }
            do {
                try autoreleasepool { try process(index) }
            } catch {
                state.withLock { $0.failure = "frame \(index): \(error)" }
                return
            }
            state.withLock {
                $0.done += 1
                progress($0.done)
            }
        }
    }
    if let failure = state.withLock({ $0.failure }) {
        FileHandle.standardError.write(Data("Person masks failed: \(failure)\n".utf8))
        exit(1)
    }
}

@main enum PersonMasks {
    static func main() {
        do {
            guard CommandLine.arguments.count == 3 else { throw CocoaError(.fileReadInvalidFileName) }
            let batch = try JSONDecoder().decode(Batch.self, from: FileHandle.standardInput.readDataToEndOfFile())
            try run(batch, URL(fileURLWithPath: CommandLine.arguments[1]), URL(fileURLWithPath: CommandLine.arguments[2]))
        } catch {
            FileHandle.standardError.write(Data("Person masks failed: \(error)\n".utf8))
            exit(1)
        }
    }
}
