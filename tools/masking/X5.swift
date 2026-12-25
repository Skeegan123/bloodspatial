// Build two upright auxiliary views centered on the sides of the X5 rig.
// These are used only for segmentation. All original image coordinates,
// calibration and poses still reach SfM unchanged.
import Foundation
import CoreGraphics
import CoreImage
import Vision

struct Mei: Decodable {
    let model: String
    let fx, fy, cx, cy, xi, max_angle_deg: Double
    let d, r: [Double]

    // V6 forward projection, as in packages/camera/src/rig_mei.blood.
    // A direction at infinity transforms by the sensor_from_rig rotation.
    // Translation is deliberately omitted. At arm's length there is
    // residual parallax, hence the extra view augments both native masks.
    func project(_ p: SIMD3<Double>, side: Int) -> (u: Double, v: Double, z: Double)? {
        let z = r[6]*p.x + r[7]*p.y + r[8]*p.z
        guard z >= cos(max_angle_deg * .pi / 180) else { return nil }
        let x = (r[0]*p.x + r[1]*p.y + r[2]*p.z) / (xi + z)
        let y = (r[3]*p.x + r[4]*p.y + r[5]*p.z) / (xi + z)
        let s = x*x + y*y
        let radial = 1 + s*(d[0] + s*(d[1] + s*(d[2] + s*(d[3] + s*d[4]))))
        let px = d[5] + s*d[7], py = d[6] + s*d[8]
        let a = x*radial + (s+2*x*x)*px + 2*x*y*py + s*(d[9]+s*d[11])
        let b = y*radial + (s+2*y*y)*py + 2*x*y*px + s*(d[10]+s*d[12])
        let u = cx + fx*a, v = cy + fy*b
        guard u >= 0, u < Double(side), v >= 0, v < Double(side) else { return nil }
        return (u,v,z)
    }
}

struct X5 {
    // Oversample the side views relative to the output probability grid so
    // projecting back to a lens doesn't punch holes in the person's mask.
    static let view = 512
    static let grid = 320
    struct Sample {
        var source: Int32 = -1
        var front: Int32 = -1
        var rear: Int32 = -1
    }
    let maps: [[Sample]]
    let side: Int

    init(_ batch: Batch) throws {
        guard let sensors = batch.sensors, sensors.count == 2,
              sensors.allSatisfy({ $0.model == "mei" && $0.d.count == 13 && $0.r.count == 9 &&
                  $0.fx > 0 && $0.fy > 0 && $0.xi > 1 && (90...110).contains($0.max_angle_deg) })
            else { throw CocoaError(.coderInvalidValue) }
        let side = batch.width, size = Self.view, grid = Self.grid
        self.side = side
        // Right/down/forward rig axes. Sweep around the full seam, with
        // overlap at both poles. Give Vision ample context on both sides.
        let angles = (0..<size).map { (Double($0)+0.5)/Double(size) - 0.5 }
        let across = angles.map { $0 * 152 * .pi / 180 }
        let along = angles.map { $0 * 212 * .pi / 180 }
        maps = [1.0, -1.0].map { sign in
            var samples = [Sample]()
            samples.reserveCapacity(size*size)
            for t in along {
                for a in across {
                    let ray = SIMD3(sign*cos(a)*cos(t), cos(a)*sin(t), -sign*sin(a))
                    var sample = Sample(), best = -1.0
                    for (j, lens) in sensors.enumerated() {
                        guard let (u,v,z) = lens.project(ray, side: side) else { continue }
                        // Source the view from the lens nearer its optical
                        // axis. Write detections to every overlapping lens.
                        if z > best {
                            sample.source = Int32((j*side + Int(v))*side + Int(u))
                            best = z
                        }
                        // The central 45° of each lens already has an
                        // upright, uncropped native prediction.
                        if z < sqrt(0.5) {
                            let scale = Double(grid)/Double(side)
                            let dst = Int32(min(grid-1, Int(v*scale))*grid + min(grid-1, Int(u*scale)))
                            if j == 0 { sample.front = dst } else { sample.rear = dst }
                        }
                    }
                    samples.append(sample)
                }
            }
            return samples
        }
    }

    func masks(for pair: [CGImage]) throws -> [Plane] {
        let size = Self.view, grid = Self.grid
        let rgb = CGColorSpaceCreateDeviceRGB(), layout = CGImageAlphaInfo.noneSkipLast.rawValue
        var output = try pair.map {
            try detect(VNImageRequestHandler(cgImage: $0, options: [:]), mode: "balanced", target: grid)
        }
        var pixels = [UInt32](repeating: 0, count: 2*side*side)
        try pixels.withUnsafeMutableBytes { data in
            for (j,image) in pair.enumerated() {
                guard let context = CGContext(data: data.baseAddress?.advanced(by: j*side*side*4),
                    width: side, height: side, bitsPerComponent: 8, bytesPerRow: side*4,
                    space: rgb, bitmapInfo: layout) else { throw CocoaError(.fileReadUnknown) }
                context.interpolationQuality = .none
                context.setBlendMode(.copy)
                context.draw(image, in: CGRect(x: 0, y: 0, width: side, height: side))
            }
        }
        for map in maps {
            // Wrapping each new bitmap in CGImage lets the system keep a
            // purgeable rendering surface for every auxiliary view. Supply
            // opaque RGBA directly to Core Image to bound working memory.
            let opaque = UInt32(0xff).bigEndian
            let view = map.map { sample in
                sample.source < 0 ? opaque : pixels[Int(sample.source)] | opaque
            }
            let image = CIImage(bitmapData: view.withUnsafeBytes { Data($0) }, bytesPerRow: size*4,
                                size: CGSize(width: size, height: size), format: .RGBA8, colorSpace: rgb)
            let extra = try detect(VNImageRequestHandler(ciImage: image, options: [:]),
                                   mode: "balanced", target: size)
            for (i,sample) in map.enumerated() where extra.bytes[i] >= 64 {
                if sample.front >= 0 { output[0].bytes[Int(sample.front)] = 255 }
                if sample.rear >= 0 { output[1].bytes[Int(sample.rear)] = 255 }
            }
        }
        return output
    }
}
