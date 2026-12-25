"use strict";

// Keep in sync with the point record layouts in buffers.py.
function cloudStride(views) {
    return views.length <= 256 ? 24 : views.length <= 65535 ? 26 : 32;
}

// Screenspace depth testing makes orbiting linear in visible points. Keep the
// same renderer for live sessions and offline files, including WebGL-free hosts.
function makeCloud(run, bytes, axes) {
    const rig = run.model === "rig";
    const offset = run.views.length * 4;
    const stride = cloudStride(run.views);
    const Index = stride === 32 ? Uint32Array : Uint16Array;
    const length = bytes ? (bytes.byteLength - offset) / stride : run.points.length;
    const samples = run.views.map(() => []);
    const crossing = new Int32Array(run.views.length);
    const coords = [0, 1, 2].map(() => new Float32Array(length));
    const counts = new Index(length);
    const strict = new Uint8Array(length);
    // A cut after frame k needs an observation on each side, even when
    // the point is absent from both frames immediately at the boundary.
    const starts = new Index(length), ends = new Index(length);
    function visible(id, minimum) {
        if (minimum === "strict") return strict[id];
        if (typeof minimum === "number") return counts[id] >= minimum;
        return counts[id] >= 3 && starts[id] <= minimum.cut && ends[id] > minimum.cut;
    }
    const colors = {color: new Uint32Array(length), tracks: new Uint32Array(length), error: new Uint32Array(length)};
    const rgba = (r,g,b) => r | (g << 8) | (b << 16) | (255 << 24);
    function store(i, x, y, z, rgb, count, error) {
        for (let j = 0; j < 3; j++) {
            const row = axes[j];
            coords[j][i] = row[0]*x + row[1]*y + row[2]*z;
        }
        counts[i] = count;
        colors.color[i] = rgb;
        colors.tracks[i] = count < 3 ? rgba(164,164,175) : count === 3 ? rgba(100,213,176) : rgba(255,208,130);
        colors.error[i] = error < (rig ? .15 : .5) ? rgba(100,213,176) :
            error < (rig ? .5 : 2) ? rgba(255,189,99) : rgba(255,53,77);
    }
    if (bytes) {
        const data = new DataView(bytes);
        for (let k = 0; k < crossing.length; k++) crossing[k] = data.getInt32(k*4, true);
        for (let i = 0, k = offset; i < length; i++, k += stride) {
            strict[i] = data.getUint8(k+15);
            if (stride === 32) {
                starts[i] = data.getUint32(k+24,true);
                ends[i] = data.getUint32(k+28,true);
            } else {
                starts[i] = stride === 24 ? data.getUint8(k+22) : data.getUint16(k+22,true);
                ends[i] = stride === 24 ? data.getUint8(k+23) : data.getUint16(k+24,true);
            }
            store(i, data.getFloat32(k,true), data.getFloat32(k+4,true), data.getFloat32(k+8,true),
                  rgba(data.getUint8(k+12), data.getUint8(k+13), data.getUint8(k+14)),
                  stride === 32 ? data.getUint32(k+20,true) : data.getUint16(k+20,true), data.getFloat32(k+16,true));
        }
    } else {
        run.points.forEach((p,i) => {
            strict[i] = p.strict ? 1 : 0;
            const count = new Set(p.obs.map(o => o.i)).size;
            let squared = 0, first = run.views.length, last = -1;
            for (const o of p.obs) {
                first = Math.min(first, o.i);
                last = Math.max(last, o.i);
                samples[o.i].push({sample: o, count, id:i});
                squared += rig ? o.error_deg**2 : (o.x - o.u)**2 + (o.y - o.v)**2;
            }
            // One contribution per cut, even for tracks crossing many frames.
            starts[i] = first;
            ends[i] = last;
            crossing[first]++;
            crossing[last]--;
            store(i, ...p.xyz, rgba(...p.rgb), count, Math.sqrt(squared / p.obs.length));
        });
        for (let i = 1; i < crossing.length; i++) crossing[i] += crossing[i - 1];
    }

    // Sample the filtered points so even sparse cuts keep all their landmarks.
    // Keep original IDs for picking, with a stable subset throughout a gesture.
    const budget = 135000;
    let preview, previewFilter;
    function motionPoints(minimum) {
        if (preview && previewFilter === minimum) return preview;
        const n = count(minimum);
        const step = Math.max(1, Math.ceil(n / budget));
        preview = new Uint32Array(Math.ceil(n / step));
        for (let i = 0, seen = 0, k = 0; i < length; i++) {
            if (visible(i, minimum) && seen++ % step === 0) preview[k++] = i;
        }
        previewFilter = minimum;
        return preview;
    }

    // Keep the native canvas dimensions and reuse both raster sizes across gestures.
    const layer = document.createElement("canvas");
    const context = layer.getContext("2d");
    // Keep the owner of the visible pixel so a click can resolve exactly
    // the landmark the user sees. Depth only needs one value per point.
    let pixels, coarse, owners, tile;
    const depth = new Float32Array(length);
    function draw(target, right, down, forward, origin, scale, size, minimum, mode, interacting = false) {
        const ids = interacting && length > budget ? motionPoints(minimum) : null;
        if (!owners || target.canvas.width !== layer.width || target.canvas.height !== layer.height) {
            layer.width = target.canvas.width;
            layer.height = target.canvas.height;
            owners = new Int32Array(layer.width*layer.height);
            pixels = coarse = null;
        }
        tile = ids && size >= 4 && owners.length > 1500000 ? 2 : 1;
        const width = Math.ceil(layer.width/tile), height = Math.ceil(layer.height/tile);
        const buffer = tile === 2 ? (coarse ??= context.createImageData(width, height))
                                 : (pixels ??= context.createImageData(width, height));
        const paint = new Uint32Array(buffer.data.buffer);
        owners.fill(-1, 0, width*height);
        paint.fill(0);
        const color = colors[mode];
        const [xs,ys,zs] = coords;
        scale /= tile;
        size = Math.round(size/tile);
        const ox = origin[0]/tile - (size - 1)/2, oy = origin[1]/tile - (size - 1)/2;
        const total = ids ? ids.length : length;
        for (let slot = 0; slot < total; slot++) {
            const i = ids ? ids[slot] : slot;
            if (!ids && !visible(i, minimum)) continue;
            const a = xs[i], b = ys[i], c = zs[i];
            const px = ox + (right[0]*a + right[1]*b + right[2]*c)*scale;
            const py = oy + (down[0]*a + down[1]*b + down[2]*c)*scale;
            // Cull before rounding. The first pixel includes the half-pixel
            // just outside the viewport and ends strictly below 0.5.
            if (px < -.5 || px >= width-size+.5 || py < -.5 || py >= height-size+.5) continue;
            const x = px < .5 ? 0 : Math.floor(px+.5);
            const y = py < .5 ? 0 : Math.floor(py+.5);
            const z = forward[0]*a + forward[1]*b + forward[2]*c;
            depth[i] = z;
            for (let j = 0; j < size; j++) {
                const trim = size >= 3 && (j === 0 || j === size-1) ? 1 : 0;
                const row = x + (y+j)*width;
                for (let k = row + trim; k < row+size-trim; k++) {
                    if (owners[k] < 0 || z < depth[owners[k]]) {
                        paint[k] = color[i];
                        owners[k] = i;
                    }
                }
            }
        }
        context.putImageData(buffer, 0, 0);
        target.save();
        target.resetTransform();
        target.imageSmoothingEnabled = false;
        target.drawImage(layer, 0, 0, width, height, 0, 0, width*tile, height*tile);
        target.restore();
    }
    function pick(x, y, radius) {
        if (!owners) return -1;
        const {width, height} = layer;
        const columns = Math.ceil(width/tile);
        let id = -1, best = radius*radius;
        for (let j = Math.max(0,Math.ceil(y-radius)); j <= Math.min(height-1,y+radius); j++) {
            const row = Math.floor(j/tile)*columns;
            for (let i = Math.max(0,Math.ceil(x-radius)); i <= Math.min(width-1,x+radius); i++) {
                const p = owners[row + Math.floor(i/tile)];
                if (p < 0) continue;
                const distance = (i-x)**2 + (j-y)**2;
                if (distance < best || (distance === best && (id < 0 || depth[p] < depth[id]))) {
                    id = p;
                    best = distance;
                }
            }
        }
        return id;
    }
    function count(minimum) {
        let n = 0;
        for (let i = 0; i < length; i++) if (visible(i, minimum)) n++;
        return n;
    }
    function ply(minimum, ground = null) {
        // Use source XYZ and RGB, before the viewer's basis and color maps.
        // The live buffer starts each point with these 15 little-endian bytes.
        const n = count(minimum);
        const header = [
            "ply", "format binary_little_endian 1.0", "element vertex " + n,
            "property float x", "property float y", "property float z",
            "property uchar red", "property uchar green", "property uchar blue", "end_header", ""
        ].join("\n");
        const vertices = new Uint8Array(n*15);
        const source = bytes && new Uint8Array(bytes);
        const data = new DataView(vertices.buffer);
        for (let i = 0, k = 0; i < length; i++) {
            if (!visible(i, minimum)) continue;
            if (source) {
                const start = offset + stride*i;
                vertices.set(source.subarray(start, start+15), k);
            } else {
                const p = run.points[i];
                for (let j = 0; j < 3; j++) data.setFloat32(k+4*j, p.xyz[j], true);
                vertices.set(p.rgb, k+12);
            }
            if (ground) {
                const {r, origin} = ground;
                const x = data.getFloat32(k,true)-origin[0], y = data.getFloat32(k+4,true)-origin[1],
                      z = data.getFloat32(k+8,true)-origin[2];
                for (let j = 0; j < 3; j++) {
                    data.setFloat32(k+4*j, r[3*j]*x + r[3*j+1]*y + r[3*j+2]*z, true);
                }
            }
            k += 15;
        }
        return new Blob([header, vertices], {type:"application/octet-stream"});
    }
    return {length, coords, counts, samples, crossing, draw, pick, visible, strict, count, ply};
}
