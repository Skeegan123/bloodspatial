"use strict";
const get = id => document.getElementById(id);
const number = (x, digits = 0, suffix = "") => Number.isFinite(x)
    ? x.toLocaleString("en-US", {minimumFractionDigits: digits, maximumFractionDigits: digits}) + suffix : "—";
const pressed = (node, state) => node.setAttribute("aria-pressed", state);
const active = node => node.getAttribute("aria-pressed") === "true";
function add(parent, tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    parent.append(node);
    return node;
}
function stat(parent, label, value) {
    const line = add(parent, "div", undefined, "stat line");
    add(line, "span", label);
    add(line, "b", value);
}

function showRun({run, name: runName, photos, scores, masks = [], live = null}) {
    run.pairs ??= [];
    const {views, pairs} = run;
    const draft = live?.draft;
    let previewing = !!live?.preview;
    const points = run.points ?? {length: run.point_count ?? (live.geometry.byteLength - 4 * views.length) / cloudStride(views)};
    const rig = run.model === "rig";
    const ground = rig && !draft && run.ground;
    const repair = rig && run.repair;
    const inserted = i => repair && i >= repair.left_frames && i < repair.left_frames + repair.inserted_frames;
    const range = (a, b) => a === b ? String(a + 1) : (a + 1) + "–" + (b + 1);
    const unit = rig ? "°" : " px";
    const registered = views.filter(v => v.registered);
    const support = get("support");
    let minimum = 2, previousSupport = "2";
    const crossingOption = new Option("Cut · 3+", "cut");
    crossingOption.title = "Pin tracks seen in at least three frames across the selected cut";
    for (let n = 3; n <= Math.min(5, registered.length); n++) {
        support.add(new Option("Views · " + n + "+", n));
    }
    if (rig && run.schema === 2 && registered.length >= 3) {
        const option = new Option("Strict · 3+", "strict");
        option.title = "3+ frames, 2–178° parallax, every error ≤ 0.15°";
        support.add(option);
        support.add(crossingOption);
    }
    const coverage = registered.length + " / " + views.length;
    get("run-name").textContent = runName;
    document.title = runName + " · BloodSpatial Studio";
    get("status").textContent = scores ? (scores.passed ? "Targets met" : "Targets missed") : "Saved run";
    if (scores) get("status").className = scores.passed ? "pass" : "fail";
    get("count").textContent = number(points.length) + " points";
    get("coverage").textContent = draft ? views.length + " frames" : coverage + (live ? " frames" : " registered");
    get("count").hidden = !!draft;
    get("empty").hidden = !draft;
    if (live) {
        get("status").textContent = draft ? "Ready" : "Saved";
        get("status").className = "pass";
        if (!draft && registered.length !== views.length) {
            get("status").textContent = "Partial";
            get("status").className = "partial";
        }
    }

    const summary = get("summary");
    if (repair) {
        if (!scores && !live) {
            get("status").textContent = "Repaired";
            get("status").className = "pass";
        }
        add(summary, "h3", "Local repair");
        const last = repair.left_frames + repair.inserted_frames - 1;
        stat(summary, "Inserted frames", range(repair.left_frames, last));
        stat(summary, "Weakest cut · 3+ views", number(repair.min_crossing_tracks) + " tracks");
        stat(summary, "Boundary frames · left / right", repair.overlap_left + " / " + repair.overlap_right);
        stat(summary, "Angular fit · left / right", number(repair.left_fit_deg, 3, "°") + " / " + number(repair.right_fit_deg, 3, "°"));
        stat(summary, "Left poses unchanged", number(repair.left_frames));
        stat(summary, "Right poses moved together", number(repair.right_frames));
        stat(summary, "Right scale factor", number(repair.right_scale, 3, "×"));
        stat(summary, "Points reused", number(repair.reused_points));
        stat(summary, "Local solve", number(repair.local_frames) + " frames · " + number(repair.local_pairs) + " pairs");
        if (repair.return_pairs) {
            stat(summary, "Return pairs checked", number(repair.return_pairs));
            stat(summary, "Adjusted from return visits", repair.return_adjusted ? "Yes" : "No");
        }
    }
    const walk = run.walk;
    const omitted = walk?.omitted?.length || 0;
    add(summary, "h3", walk ? "Saved walkthrough" :
        registered.length === views.length ? "Full reconstruction" : "Partial reconstruction");
    stat(summary, walk ? "Registered · saved positions" : "Registered views", coverage);
    if (omitted) {
        stat(summary, "Omitted source positions", number(omitted));
        for (const entry of walk.omitted.slice(0,5)) {
            stat(summary, "Source frame " + entry.frame, entry.reason || "Omitted");
        }
    }
    stat(summary, "Sparse points", number(points.length));
    stat(summary, "Tracks in 3+ views", number(run.tracks3));
    if (rig) {
        stat(summary, "Lenses per frame", run.sensors.length);
        stat(summary, "Projection", [...new Set(run.sensors.map(s => s.model))].join(", "));
        const masked = views.filter(v => v.masks?.length).length;
        if (masked) stat(summary, "Masked frames", masked + " / " + views.length);
        if (run.high_detail) stat(summary, "Feature detection", "High detail");
        if (run.adaptive) stat(summary, "Feature detection", "Adaptive");
        if (walk) {
            if (walk.fusion) stat(summary, "Saved observations", number(walk.fusion.observations));
            if (walk.track_graph?.accepted) stat(summary, "Verified track links", number(walk.track_graph.geometry?.links));
        } else if (!repair && run.pose_tracks !== undefined && views.length > 64 && !run.raw_tracks) {
            stat(summary, "Pose refinement", run.pose_tracks ? number(run.pose_tracks) + " tracks" : "No update");
            if (run.revisit_pairs) {
                stat(summary, "Revisit pairs used", run.revisit_verified + " / " + run.revisit_pairs);
                stat(summary, "Revisit links", number(run.revisit_inliers));
            }
        }
        if (run.raw_tracks !== undefined) {
            stat(summary, "Landmarks", run.raw_tracks ? "Raw" : "Refined");
            stat(summary, "Only two frames", number(points.length - run.tracks3));
            if (!run.raw_tracks && !walk) {
                stat(summary, repair ? "Filtered in local solve" : "Removed by quality checks", number(run.quality_rejected_tracks));
                if (run.patch_rejected_tracks !== undefined)
                    stat(summary, "Of those, weak patch support", number(run.patch_rejected_tracks));
            }
        }
        stat(summary, "Scale", "Unverified");
        if (run.suspect_scale) {
            stat(summary, "Warning", "Implausible depth");
            get("status").textContent = "Check scale";
            get("status").className = "fail";
        }
    } else {
        stat(summary, "Verified pairs", pairs.filter(p => p.valid).length + " / " + pairs.length);
    }
    if (run.pair_window) stat(summary, rig ? "Local window" : "Pair window", run.pair_window + " frames");
    add(summary, "h3", "Reprojection error");
    stat(summary, "Median", number(rig ? run.median_deg : run.median_px, 3, unit));
    stat(summary, "95th percentile", number(rig ? run.p95_deg : run.p95_px, 3, unit));
    let saveGround;
    if (ground) {
        add(summary, "h3", "Floor alignment");
        stat(summary, "Grid", ground.walls ? "Floor and walls" : "Floor");
        stat(summary, "Up estimate", ground.reference === "gravity" ? "Accelerometer" : "Camera poses");
        stat(summary, "Tilt correction", number(ground.tilt_deg, 2, "°"));
        stat(summary, "Floor in sample", number(ground.support) + " / " + number(ground.sampled));
        stat(summary, "Median deviation", number(100*ground.median_error/ground.camera_height, 2, "% of camera height"));
        saveGround = add(summary, "button", "Export aligned PLY");
        saveGround.title = "Save the filtered points with the floor at Z = 0. The toolbar exports original coordinates.";
        saveGround.disabled = previewing;
    } else if (!draft && run.ground === null) {
        stat(summary, "Floor alignment", "No reliable plane");
    }
    if (scores) {
        add(summary, "h3", "Reference alignment");
        stat(summary, "Median relative rotation", number(scores.median_relative_rotation_deg, 3, "°"));
        stat(summary, "Center RMSE / span", number((scores.center_rmse_over_span ?? NaN) * 100, 2, "%"));
    }

    const timing = get("timing");
    const stages = [
        ["Matcher startup", run.backend_ms],
        [rig && run.threads ? "Decode + previews" : "Decode", run.decode_ms], ["Feature extraction", run.features_ms],
        ["Matching", run.match_ms], ["Pair verification", run.verify_ms],
        [rig ? "Mapping + bundle adjustment" : "Registration", run.map_ms],
        [repair ? "Refinement + merge" : rig ? (run.pose_tracks ? "Pose + landmark refinement" : "Landmark refinement") : "Refinement", run.refine_ms]
    ].filter(([,ms]) => Number.isFinite(ms));
    if (run.cache_enabled) {
        add(timing, "h3", walk ? "Cache across section requests" : repair ? "Repair cache" : "Cache");
        if (walk) {
            stat(timing, "Lens feature sets reused", number(run.lens_features_reused));
            stat(timing, "Lens pairs reused", number(run.lens_pairs_reused));
        } else {
            stat(timing, "Feature sets reused", run.features_reused + " / " + (repair ? repair.local_frames : views.length));
            stat(timing, "Pairs reused", run.pairs_reused + " / " + (repair ? repair.local_pairs : pairs.length - (run.revisit_pairs || 0)));
        }
        if (repair && repair.return_frames) stat(timing, "Return views reused", repair.return_cache_hits + " / " + repair.return_frames);
        if (run.cache_write_failures) stat(timing, "Failed writes", run.cache_write_failures);
    }
    const total = stages.reduce((sum, [,ms]) => sum + ms, 0);
    if (walk) {
        add(timing, "h3", "Final walk pass");
        if (Number.isFinite(walk.loops?.seconds)) stat(timing, "Return search and refinement", number(walk.loops.seconds, 2, " s"));
        if (Number.isFinite(walk.track_graph?.total_seconds))
            stat(timing, "Of that, track graph", number(walk.track_graph.total_seconds, 2, " s"));
        if (Number.isFinite(walk.fusion_seconds)) stat(timing, "Final fusion", number(walk.fusion_seconds, 2, " s"));
        if (walk.child_peak_bytes > 0) stat(timing, "Largest child process", number(walk.child_peak_bytes / 1048576, 1, " MiB"));
    }
    add(timing, "h3", walk ? "Section reports" : "Processing");
    if (walk) add(timing, "p", "These stage times include cached section reports. They exclude video preparation, failed attempts and final fusion.");
    if (run.backend) stat(timing, "Compute backend", run.backend.toUpperCase());
    if (run.backend_requested) stat(timing, "Requested", run.backend_requested);
    if (run.gpu_pairs !== undefined) stat(timing, "GPU lens pairs", number(run.gpu_pairs));
    if (run.gpu_revisit_pairs) stat(timing, "GPU return pairs", number(run.gpu_revisit_pairs));
    if (run.gpu_fallbacks) stat(timing, "CPU retries", number(run.gpu_fallbacks));
    if (run.threads) stat(timing, "CPU worker limit", number(run.threads));
    for (const [label,ms] of stages) {
        stat(timing, label, ms > 0 && ms < .1 ? "<0.1 ms" : ms >= 1000 ? number(ms/1000, 2, " s") : number(ms, 1, " ms"));
        if (total > 0) add(add(timing, "div", undefined, "bar"), "div").style.width = ms / total * 100 + "%";
    }
    if (!walk && stages.length) stat(timing, "Stages before export", number(total, 1, " ms"));
    stat(timing, walk ? "Largest section peak" : "Peak memory", run.peak_bytes > 0 ? number(run.peak_bytes / 1048576, 1, " MiB") : "—");
    // Large captures can have tens of thousands of pairs. Keep this table
    // out of the startup path and bound the number of live rows.
    function pairPage(start) {
        const panel = get("pairs");
        panel.replaceChildren();
        const stop = Math.min(start+200, pairs.length);
        if (pairs.length > 200) {
            const pages = add(panel, "div", undefined, "line");
            const previous = add(pages, "button", "Previous");
            previous.disabled = !start;
            previous.onclick = () => pairPage(start-200);
            add(pages, "span", range(start,stop-1)+" of "+number(pairs.length));
            const next = add(pages, "button", "Next");
            next.disabled = stop === pairs.length;
            next.onclick = () => pairPage(stop);
        }
        const table = add(panel, "table");
        const head = add(table, "tr");
        const columns = rig ? ["Frames", "Candidates", "Shared tracks"] : ["Views", "Candidates", "Inliers", "Parallax"];
        if (run.revisit_pairs) columns.push("Revisit links");
        for (const label of columns) add(head, "th", label);
        for (const p of pairs.slice(start, stop)) {
            const revisit = run.revisit_pairs && p.b - p.a > run.pair_window;
            const accepted = rig ? (revisit ? p.revisit_links : p.shared_tracks) : p.valid;
            const row = add(table, "tr", undefined, accepted ? "" : "invalid");
            row.title = views[p.a].name + " / " + views[p.b].name;
            add(row, "td", (p.a + 1) + "–" + (p.b + 1));
            add(row, "td", number(p.candidates));
            if (rig) {
                add(row, "td", number(p.shared_tracks));
                if (run.revisit_pairs) add(row, "td", revisit ? number(p.revisit_links) : "—");
                continue;
            }
            add(row, "td", number(p.inliers));
            add(row, "td", p.valid ? number(p.parallax_deg, 1, "°") : "Rejected");
        }
        panel.scrollTop = 0;
    }
    const tabs = document.querySelectorAll("[data-tab]");
    for (const tab of tabs) tab.onclick = () => {
        if (tab.dataset.tab === "pairs" && !get("pairs").children.length) pairPage(0);
        for (const node of tabs) {
            get(node.dataset.tab).hidden = node !== tab;
            pressed(node, node === tab);
        }
    };

    if (draft) {
        get("summary").replaceChildren();
        add(summary, "h3", "Source");
        stat(summary, "Frames", number(views.length));
        stat(summary, "Lenses per frame", run.sensors.length);
        stat(summary, "Lens resolution", run.width / run.sensors.length + " × " + run.height);
        stat(summary, "Projection", [...new Set(run.sensors.map(s => s.model))].join(", "));
        document.querySelector(".report .tabs").hidden = true;
        get("support").disabled = true;
        for (const item of document.querySelectorAll("[data-mode],#show-cameras")) item.disabled = true;
    }

    // All display transforms stay independent of the selected image.
    const dot = (a,b) => a[0]*b[0] + a[1]*b[1] + a[2]*b[2];
    const minus = (a,b) => a.map((x,i) => x - b[i]);
    const plus = (a,b) => a.map((x,i) => x + b[i]);
    const rows = r => [r.slice(0,3), r.slice(3,6), r.slice(6,9)];
    const cameraAxes = registered.length ? rows(registered[Math.floor(registered.length/2)].r) : rows([1,0,0,0,1,0,0,0,1]);
    // The viewport uses right/down/forward. Exports use right/forward/up.
    const rotation = ground ? [ground.r.slice(0,3), ground.r.slice(6).map(v => -v), ground.r.slice(3,6)]
                            : levelAxes(run.walk, cameraAxes);
    const local = p => rotation.map(axis => dot(axis, p));
    const cloud = makeCloud(run, live?.geometry, rotation);
    const {samples: observations, crossing} = cloud;
    const save = get("export-ply");
    save.hidden = !!draft || !cloud.length;
    if (previewing) {
        save.disabled = support.disabled = get("pick-point").disabled = true;
        get("count").textContent = "Preview · " + number(cloud.length) + " of " + number(points.length);
    }
    function exportPoints(aligned) {
        const tag = support.value === "cut" ? "cut-" + (minimum.cut+1) + "-" + (minimum.cut+2) :
                    support.value === "strict" ? "strict" : minimum === 2 ? "all" : minimum + "plus";
        const link = document.createElement("a");
        link.download = "bloodspatial-" + (aligned ? "aligned-" : "") + tag + ".ply";
        link.href = URL.createObjectURL(cloud.ply(minimum, aligned ? ground : null));
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    }
    save.onclick = () => exportPoints(false);
    if (saveGround) saveGround.onclick = () => exportPoints(true);
    const cameras = [];
    let referencePath;
    views.forEach((v, i) => {
        if (!v.registered) return;
        // A camera point q maps to R^T (q - t) in world space.
        const toWorld = p => [0,1,2].map(k => v.r[k]*p[0] + v.r[k+3]*p[1] + v.r[k+6]*p[2]);
        cameras.push({i, index:cameras.length, xyz: local(toWorld(v.t.map(x => -x))), toWorld});
    });

    // A few distant triangulations should not shrink the scene to a pinhead.
    const lower = [], upper = [];
    for (let axis = 0; axis < 3; axis++) {
        const xs = cloud.coords[axis].slice().sort();
        const trim = Math.floor(xs.length * 0.01);
        // Avoid spreading whole walks into a single JavaScript argument list.
        let lo = xs.length ? xs[trim] : Infinity;
        let hi = xs.length ? xs[xs.length-1-trim] : -Infinity;
        for (const c of cameras) {
            lo = Math.min(lo, c.xyz[axis]);
            hi = Math.max(hi, c.xyz[axis]);
        }
        lower.push(lo === Infinity ? -1 : lo);
        upper.push(hi === -Infinity ? 1 : hi);
    }
    const span = Math.max(...minus(upper,lower)) || 1;
    const center = plus(lower,upper).map(x => x / 2);
    const grid = ground ? local(ground.origin) : [center[0], upper[1], center[2]];
    if (ground) get("show-grid").title = ground.walls ? "Grid aligned to the floor and walls" : "Grid aligned to the floor";
    for (const c of cameras) {
        c.corners = rig ? [] : [[0,0],[run.width,0],[run.width,run.height],[0,run.height]].map(([x,y]) => {
            const ray = [(x-run.cx)/run.fx, (y-run.cy)/run.fy, 1];
            return plus(c.xyz, local(c.toWorld(ray)).map(v => v * span * .078));
        });
    }

    const canvas = get("scene"), ctx = canvas.getContext("2d");
    let selected = live?.selected ?? cameras[0]?.i ?? 0, mode = "color", yaw, pitch, zoom, panX, panY;
    let width, height, pending = false, targets = [], interacting = false, settle;
    const inspector = makePointInspector(cloud,run,live,() => selected,select,() => { renderPhoto(); redraw(); });
    function redraw() {
        if (pending) return;
        pending = true;
        requestAnimationFrame(draw);
    }
    function motion() {
        if (cloud.length < 150000) return;
        interacting = true;
        clearTimeout(settle);
        settle = setTimeout(() => { interacting = false; redraw(); }, 125);
    }
    canvas.addEventListener("pointermove", e => { if (e.buttons || e.pressure) motion(); });
    canvas.addEventListener("wheel", motion, {passive:true});
    canvas.addEventListener("keydown", motion);
    // Align the first view to the long trajectory axis when the walk spans
    // a room. A slight oblique angle keeps the camera positions readable.
    let xx = 0, xz = 0, zz = 0;
    for (const {xyz} of cameras) {
        xx += (xyz[0]-center[0])**2;
        zz += (xyz[2]-center[2])**2;
        xz += (xyz[0]-center[0])*(xyz[2]-center[2]);
    }
    const initialYaw = rig ? Math.atan2(2*xz, xx-zz)/2 + .28 : .26;
    const initialPitch = rig ? .58 : .37;
    const cy = Math.cos(initialYaw), sy = Math.sin(initialYaw);
    const cp = Math.cos(initialPitch), sp = Math.sin(initialPitch);
    const horizontal = [cy,0,sy], vertical = [sp*sy,cp,-sp*cy];

    // Fit the *projected* extents, so the camera path and dense walls have
    // room to breathe on tall screens. Isolated low-parallax points can be
    // many scene widths away. F includes every one of those too.
    function bounds(axis) {
        // Sample only the quantiles. Fit must include every outlier.
        const step = Math.max(1,Math.ceil(cloud.length/32000));
        const depths = new Float32Array(Math.ceil(cloud.length/step));
        let low = Infinity, high = -Infinity;
        for (let i = 0; i < cloud.length; i++) {
            const d = cloud.coords[0][i]*axis[0] + cloud.coords[1][i]*axis[1] + cloud.coords[2][i]*axis[2];
            if (i % step === 0) depths[i/step] = d;
            low = Math.min(low,d);
            high = Math.max(high,d);
        }
        depths.sort();
        if (!depths.length) return [[-1,1],[-1,1]];
        let near = Infinity, far = -Infinity;
        for (const c of cameras) {
            for (const v of [c.xyz,...c.corners]) {
                const depth = dot(v, axis);
                near = Math.min(near, depth);
                far = Math.max(far, depth);
            }
        }
        const last = depths.length - 1, trim = Math.floor(.01 * depths.length);
        const lo = depths[trim], hi = depths[last-trim], margin = (hi-lo)*.095;
        const full = [Math.min(low,near),Math.max(high,far)];
        const walk = [Math.min(Math.max(full[0],lo-margin),near),
                      Math.max(Math.min(full[1],hi+margin),far)];
        return [walk,full];
    }
    const across = bounds(horizontal), along = bounds(vertical);
    function framing(index, x = horizontal, y = vertical) {
        const [left,right] = (x === horizontal ? across : bounds(x))[index];
        const [top,bottom] = (y === vertical ? along : bounds(y))[index];
        const dx = (left+right)/2-dot(center,x);
        const dy = (top+bottom)/2-dot(center,y);
        return {width:right-left || span, height:bottom-top || span,
                pivot:center.map((v,i) => v + dx*x[i] + dy*y[i])};
    }
    const normal = framing(0);
    let whole = framing(1);
    let frame = normal;
    function reset(all = false) {
        frame = all ? whole : normal;
        const fit = get("reset");
        fit.querySelector("span").textContent = all ? "Focus" : "Fit";
        fit.title = all ? "Frame the camera path (0)" : "Fit all points (F) · Frame the camera path (0)";
        fit.setAttribute("aria-label",fit.title);
        yaw = initialYaw;
        pitch = initialPitch;
        zoom = 1;
        panX = panY = 0;
        redraw();
    }
    function draw() {
        pending = false;
        const ratio = Math.min(devicePixelRatio || 1, 2);
        width = canvas.clientWidth;
        height = canvas.clientHeight;
        if (!width || !height) return;
        if (canvas.width !== Math.round(width*ratio) || canvas.height !== Math.round(height*ratio)) {
            canvas.width = Math.round(width*ratio);
            canvas.height = Math.round(height*ratio);
        }
        ctx.setTransform(ratio,0,0,ratio,0,0);
        ctx.clearRect(0,0,width,height);
        const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
        const right = [cy,0,sy], down = [sp*sy,cp,-sp*cy], forward = [-cp*sy,sp,cp*cy];
        const scale = .90 * zoom * Math.min((width-24)/frame.width, Math.max(20,height-98)/frame.height);
        const project = point => {
            const p = minus(point,frame.pivot);
            return [width/2 + panX + dot(right,p)*scale, height/2+10 + panY + dot(down,p)*scale, dot(forward,p)];
        };
        function line(a,b) { ctx.moveTo(a[0],a[1]); ctx.lineTo(b[0],b[1]); }
        if (active(get("show-grid"))) {
            const plane = (x,z) => project([grid[0]+x*span/10, grid[1], grid[2]+z*span/10]);
            ctx.beginPath();
            for (let i = -18; i <= 18; i++) {
                line(plane(-18,i),plane(18,i));
                line(plane(i,-18),plane(i,18));
            }
            ctx.strokeStyle = ground ? "#a4a4af26" : "#a4a4af17";
            ctx.lineWidth = .85;
            ctx.stroke();
        }
        if (cloud.length) {
            const size = Math.max(1, Math.min(8, Math.round(ratio * (cloud.length > 40000 ? 1.8 : 2.35) * Math.sqrt(zoom))));
            const offset = project([0,0,0]);
            cloud.draw(ctx, right, down, forward, [offset[0]*ratio,offset[1]*ratio], scale*ratio, size, minimum, mode, interacting);
        }
        if (referencePath) {
            ctx.save();
            const path = referencePath.map(p => p && project(p));
            ctx.lineWidth = 2;
            ctx.strokeStyle = "#a4a4af";
            ctx.setLineDash([5,3]);
            ctx.beginPath();
            for (let i = 0; i < path.length; i++) {
                if (!path[i]) continue;
                if (path[i-1]) ctx.lineTo(path[i][0],path[i][1]);
                else ctx.moveTo(path[i][0],path[i][1]);
            }
            ctx.stroke();
            if (path[selected]) {
                const [x,y] = path[selected];
                ctx.setLineDash([]);
                ctx.beginPath();
                ctx.arc(x,y,5,0,2*Math.PI);
                line(path[selected],project(cameras.find(c => c.i === selected).xyz));
                ctx.stroke();
            }
            ctx.restore();
        }
        targets = [];
        if (active(get("show-cameras"))) {
            const projected = cameras.map(c => project(c.xyz));
            if (rig) {
                ctx.beginPath();
                ctx.strokeStyle = "#ff354dbc";
                ctx.lineWidth = 1.65;
                for (let k = 1; k < cameras.length; k++) {
                    if (cameras[k].i === cameras[k-1].i + 1) line(projected[k-1], projected[k]);
                }
                ctx.stroke();
            }
            // Thin crowded markers only on screen. Every original center is a
            // selection target, and zoom reveals the individual camera axes.
            const drawn = new Map();
            const ordered = cameras.slice();
            const currentIndex = ordered.findIndex(cam => cam.i === selected);
            if (currentIndex >= 0) ordered.push(...ordered.splice(currentIndex,1));
            for (const cam of ordered) {
                const current = cam.i === selected;
                const origin = projected[cam.index];
                const [x,y] = origin;
                targets.push({x,y,i:cam.i});
                ctx.lineWidth = current ? 2 : 1.2;
                ctx.strokeStyle = current ? "#ffffff" : rig ? "#ff354dce" : "#a4a4afe8";
                ctx.fillStyle = current ? "#ff354d99" : rig ? "#ff354d24" : "#a4a4af22";
                ctx.lineJoin = "round";
                if (rig) {
                    if (x < -24 || y < -24 || x > width+24 || y > height+24) continue;
                    const spacing = cameras.length > 500 ? 46 : 24;
                    const cols = Math.ceil(width/spacing)+8;
                    const cell = Math.floor(y/spacing)*cols+Math.floor(x/spacing);
                    if (!current) {
                        let crowded = false;
                        for (let row = cell-cols; row <= cell+cols && !crowded; row += cols) {
                            for (let j = row-1; j <= row+1; j++) {
                                const p = drawn.get(j);
                                if (p && (x-p[0])**2 + (y-p[1])**2 < spacing*spacing) { crowded = true; break; }
                            }
                        }
                        if (crowded) continue;
                    }
                    drawn.set(cell, origin);
                    // This glyph marks the rig's reference direction. A 360° camera
                    // has no rectangular field of view.
                    const radius = current ? 14 : 7;
                    const face = [[-1,-.68,.55],[1,-.68,.55],[0,.92,.55],[0,0,-1]].map(vertex => {
                        const axis = local(cam.toWorld(vertex));
                        return [x + radius*dot(axis,right), y + radius*dot(axis,down)];
                    });
                    ctx.beginPath();
                    for (let j = 0; j < 3; j++) ctx.lineTo(...face[j]);
                    ctx.closePath();
                    ctx.fill();
                    for (let j = 0; j < 3; j++) line(face[j],face[3]);
                    ctx.stroke();
                    if (current) {
                        cameraBadge(ctx, x, y, width, height, selected);
                        ctx.beginPath();
                        ctx.arc(x,y,2.8,0,Math.PI*2);
                        ctx.fillStyle = "#ff354d";
                        ctx.fill();
                    }
                } else {
                    const corners = cam.corners.map(project);
                    ctx.beginPath();
                    for (let k = 0; k < corners.length; k++) {
                        line(origin,corners[k]);
                        line(corners[k],corners[(k+1)%4]);
                    }
                    ctx.stroke();
                    ctx.beginPath();
                    ctx.arc(x,y,current ? 11 : 9,0,Math.PI*2);
                    ctx.fillStyle = current ? "#ff354d" : "#101011";
                    ctx.fill();
                    ctx.stroke();
                    ctx.fillStyle = current ? "#101011" : "#ebedf0";
                    ctx.textAlign = "center";
                    ctx.textBaseline = "middle";
                    ctx.font = "600 11px system-ui";
                    ctx.fillText(String(cam.i+1),x,y);
                }
            }
        }
        if (!draft && width > 550) drawAxes(ctx,right,down,height);
        inspector.draw(ctx,project,cameras);
        if (!draft && !points.length) {
            ctx.fillStyle = "#d3d5d7";
            ctx.font = "14px system-ui";
            ctx.textAlign = "center";
            ctx.fillText("No reconstructed points",width/2,height/2);
        }
    }
    reset();
    new ResizeObserver(redraw).observe(canvas);
    for (const id of ["show-cameras","show-grid"]) get(id).onclick = () => {
        pressed(get(id), !active(get(id)));
        redraw();
    };
    get("reset").onclick = () => reset(frame !== whole);
    const modes = document.querySelectorAll("[data-mode]");
    for (const button of modes) button.onclick = () => {
        mode = button.dataset.mode;
        for (const m of modes) pressed(m, m === button);
        const labels = {
            color: [],
            tracks: [["#a4a4af","2 views"],["#64d5b0","3 views"],["#ffd082","4+ views"]],
            error: rig ? [["#64d5b0","RMS < 0.15°"],["#ffbd63","0.15–0.5°"],["#ff354d","≥ 0.5°"]]
                : [["#64d5b0","RMS < 0.5 px"],["#ffbd63","0.5–2 px"],["#ff354d","≥ 2 px"]]
        };
        get("legend").replaceChildren();
        for (const [color,label] of labels[mode]) {
            const item = add(get("legend"),"span");
            add(item,"i").style.background = color;
            item.append(label);
        }
        redraw();
    };

    function zoomAt(factor, x, y) {
        const next = Math.max(.2, Math.min(20, zoom * factor));
        panX += (x-width/2-panX) * (1-next/zoom);
        panY += (y-height/2-10-panY) * (1-next/zoom);
        zoom = next;
        redraw();
    }
    function orbit(dx,dy) {
        // The projection uses +Z forward and +Y down. The near side of
        // the cloud should follow the pointer along both screen axes.
        yaw -= dx*.005;
        pitch = Math.max(-1.56,Math.min(1.56,pitch + dy*.005));
        redraw();
    }
    canvas.onwheel = e => {
        e.preventDefault();
        const pixels = e.deltaY * (e.deltaMode === 1 ? 32 : e.deltaMode === 2 ? height : 1);
        zoomAt(Math.exp(-pixels * (e.ctrlKey ? .01 : .0008)), e.offsetX,e.offsetY);
    };
    canvas.onkeydown = e => {
        const moves = {
            ArrowLeft: [-8,0], ArrowRight: [8,0], ArrowDown: [0,8], ArrowUp: [0,-8]
        };
        if (Object.hasOwn(moves,e.key)) orbit(...moves[e.key]);
        else if (e.key === "0") reset();
        else if (e.key.toLowerCase() === "f") reset(true);
        else if (["+", "=", "-"].includes(e.key)) zoomAt(e.key === "-" ? .85 : 1/.85,width/2,height/2);
        else return;
        e.preventDefault();
    };
    canvas.oncontextmenu = e => e.preventDefault();
    const pointers = new Map();
    let dragged, panning;
    const controls = navigationTools(canvas, () => {
        reset();
        pitch = Math.PI/2;
        if (ground?.walls) yaw = Math.round(yaw / (Math.PI/2)) * (Math.PI/2);
        const right = ground?.walls ? [Math.cos(yaw),0,Math.sin(yaw)] : horizontal;
        frame = framing(0,right,[right[2],0,-right[0]]);
    });
    canvas.ondblclick = e => {
        if (inspector.active || e.button !== 0 || draft || e.shiftKey) return;
        const ratio = canvas.width/canvas.clientWidth;
        const id = cloud.pick(e.offsetX*ratio,e.offsetY*ratio,10*ratio);
        if (id < 0) return;
        frame = {...frame, pivot:cloud.coords.map(axis => axis[id])};
        panX = panY = 0;
        redraw();
    };
    canvas.onpointerdown = e => {
        canvas.setPointerCapture(e.pointerId);
        dragged = pointers.size > 0;
        if (e.button === 1) e.preventDefault();
        panning = e.shiftKey || e.button === 2 || (e.button === 0 && active(controls.pan));
        pointers.set(e.pointerId, [e.offsetX,e.offsetY]);
    };
    canvas.onpointermove = e => {
        const last = pointers.get(e.pointerId);
        if (!last) return;
        const x = e.offsetX, y = e.offsetY;
        const dx = x-last[0], dy = y-last[1];
        if (!dragged && Math.hypot(dx,dy) < 3) return;
        dragged = true;
        if (pointers.size === 2) {
            const [u,v] = [...pointers.values()].find(p => p !== last);
            const d = Math.hypot(last[0]-u,last[1]-v);
            panX += dx/2;
            panY += dy/2;
            if (d > 0) zoomAt(Math.hypot(x-u,y-v)/d, (x+u)/2,(y+v)/2);
        } else if (panning) {
            panX += dx;
            panY += dy;
            redraw();
        } else orbit(dx,dy);
        pointers.set(e.pointerId,[x,y]);
    };
    canvas.onlostpointercapture = e => pointers.delete(e.pointerId);
    canvas.onpointerup = e => {
        pointers.delete(e.pointerId);
        if (dragged || e.button !== 0 || (panning && !e.shiftKey)) return;
        if (inspector.active && !e.shiftKey) { inspector.fromCloud(e); return; }
        let target, distance = 16;
        for (const marker of targets) {
            const gap = Math.hypot(e.offsetX-marker.x, e.offsetY-marker.y);
            if (gap < distance) { target = marker; distance = gap; }
        }
        if (target) pick(target.i,e);
    };

    const dialog = get("photo-dialog");
    function pick(i, event) {
        if (event.shiftKey && live?.setGap) live.setGap(Math.min(selected,i)+1, Math.max(selected,i)+1);
        select(i);
    }
    const film = get("film");
    const images = Array(views.length);
    const thumbnails = views.map((view,i) => {
        const thumb = add(film,"button",undefined,draft || view.registered ? "" : "rejected");
        thumb.tabIndex = -1;
        thumb.dataset.index = i;
        thumb.title = view.name + (draft || view.registered ? "" : " · " + view.reason);
        const sample = live?.frames?.[i].samples?.[0];
        if (sample?.pts != null) thumb.title += " · PTS " + sample.pts + " × " + sample.time_base.join("/") + " s";
        if (live?.canRepair) thumb.title += " · Shift-click to set gap from current frame";
        thumb.setAttribute("aria-label", "Frame " + (i+1) + ", " + view.name);
        if (inserted(i)) {
            thumb.classList.add("inserted");
            thumb.title += " · Inserted during repair";
        }
        thumb.onclick = e => pick(i,e);
        add(thumb,"div",undefined,"thumb");
        add(thumb,"span",String(i+1));
        return thumb;
    });
    function createImages(i) {
        const holder = thumbnails[i].firstElementChild;
        const sources = live ? photos[i] : [photos[i] && "data:image/jpeg;base64," + photos[i]];
        images[i] = sources.map(source => {
            const image = add(holder,"img");
            image.alt = "";
            image.decoding = "async";
            image.onload = () => { if (selected === i) renderPhoto(); };
            image.onerror = image.onload;
            if (source && !live) image.src = source;
            return image;
        });
    }
    if (!live) views.forEach((_,i) => createImages(i));
    // A long walk can contain several GiB of decoded images. Request only
    // the visible strip and its neighbors, dropping old full-size sources.
    const loadedPhotos = new Set();
    const visiblePhotos = new Set();
    function requestPhoto(i) {
        if (!live) return;
        if (!images[i]) createImages(i);
        loadedPhotos.delete(i);
        loadedPhotos.add(i);
        images[i].forEach((img,j) => {
            if (!img.hasAttribute("src")) img.src = photos[i][j];
        });
        const capacity = Math.ceil(film.clientWidth / Math.max(1,thumbnails[0].offsetWidth)) + 8;
        while (loadedPhotos.size > capacity) {
            const oldest = [...loadedPhotos].find(k => k !== selected && !visiblePhotos.has(k));
            if (oldest === undefined) return;
            loadedPhotos.delete(oldest);
            images[oldest].forEach(img => { img.removeAttribute("src"); img.remove(); });
            images[oldest] = null;
        }
    }
    if (live) {
        const visible = new IntersectionObserver(entries => {
            for (const entry of entries) {
                const i = Number(entry.target.dataset.index);
                if (entry.isIntersecting && entry.intersectionRect.width > 0) visiblePhotos.add(i);
                else visiblePhotos.delete(i);
            }
            for (const i of visiblePhotos) requestPhoto(i);
        }, {root:film,rootMargin:"0px 140px"});
        for (const thumb of thumbnails) visible.observe(thumb);
    }
    const page = delta => {
        const step = film.children[0].offsetWidth + 9;
        select(Math.max(0,Math.min(views.length-1,selected+delta*Math.max(1,Math.floor(film.clientWidth/step)))));
    };
    get("back").onclick = () => page(-1);
    get("forward").onclick = () => page(1);
    function reveal(scroller, element, center = false) {
        const offset = element.offsetLeft;
        if (center || offset < scroller.scrollLeft || offset + element.offsetWidth > scroller.scrollLeft + scroller.clientWidth) {
            scroller.scrollLeft = offset - (scroller.clientWidth - element.offsetWidth)/2;
        }
    }
    const cuts = get("cuts");
    const cutAt = i => Math.max(0, i - 1);
    if (rig && !draft && views.length > 1) {
        get("connectivity").hidden = false;
        const peak = crossing.reduce((peak, count) => Math.max(peak, count), 1);
        const missing = i => !views[i].registered || !views[i + 1].registered;
        const label = i => {
            const cut = (i + 1) + " → " + (i + 2) + " · ";
            if (missing(i) && !crossing[i]) return cut + "Unregistered";
            return cut + number(crossing[i]) + (crossing[i] === 1 ? " track" : " tracks") +
                (missing(i) ? " · Unregistered frame" : "");
        };
        for (let i = 0; i < views.length - 1; i++) {
            const bar = add(cuts, "button");
            bar.tabIndex = -1;
            const state = !crossing[i] ? (missing(i) ? "missing" : "gap") :
                inserted(i) || inserted(i + 1) ? "bridge" : "supported";
            bar.className = state;
            bar.title = label(i);
            bar.setAttribute("aria-label", bar.title);
            bar.style.setProperty("--height", 100 * crossing[i] / peak + "%");
            bar.onclick = e => pick(i + 1,e);
            if ((i+2) % (views.length <= 20 ? 2 : 5) === 0 && i+2 < views.length) add(bar, "span", String(i+2));
            bar.onmouseenter = () => { get("crossing").textContent = bar.title; };
            bar.onkeydown = event => {
                if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
                event.preventDefault();
                const next = cuts.children[i + (event.key === "ArrowRight" ? 1 : -1)];
                if (next) { next.focus(); next.click(); }
            };
        }
        const tickVisibility = new IntersectionObserver(entries => {
            for (const entry of entries) {
                entry.target.style.visibility = entry.intersectionRatio >= .99 ? "visible" : "hidden";
            }
        }, {root:cuts,threshold:[.99]});
        for (const tick of cuts.querySelectorAll("span")) tickVisibility.observe(tick);
        cuts.onmouseleave = () => { get("crossing").textContent = label(cutAt(selected)); };
        const jump = (text, i, type) => {
            const button = add(get("spans"), "button", text, type);
            button.onclick = () => select(i);
        };
        for (let i = 0; i < views.length; i++) {
            if (!views[i].registered) {
                const first = i;
                while (i + 1 < views.length && !views[i + 1].registered) i++;
                jump("Unregistered · " + range(first, i), first, "missing");
            } else if (i + 1 < views.length && !missing(i) && !crossing[i]) {
                jump("No crossing tracks · " + range(i, i + 1), i + 1, "gap");
            }
        }
        if (repair) {
            const first = repair.left_frames, last = first + repair.inserted_frames - 1;
            jump("Inserted · " + range(first, last), first, "bridge");
            jump("Left · " + number(crossing[first - 1]) + " tracks", first, "bridge");
            jump("Right · " + number(crossing[last]) + " tracks", last + 1, "bridge");
        }
    }

    // Keep a single decoded overlay. A long walk can have hundreds of lens masks.
    let maskView = -1, maskLayer, maskGeneration = 0;
    async function loadMask(i, id) {
        maskView = i;
        maskLayer = null;
        const lenses = await Promise.all(masks[i].map(async data => {
            const img = new Image();
            img.src = live ? data : "data:image/png;base64," + data;
            await img.decode();
            return img;
        }));
        if (maskView !== i || id !== maskGeneration) return;
        const layer = document.createElement("canvas");
        layer.width = run.width;
        layer.height = run.height;
        const c = layer.getContext("2d");
        const w = run.width / lenses.length;
        lenses.forEach((img,j) => c.drawImage(img,j*w,0,w,run.height));
        const pixels = c.getImageData(0,0,run.width,run.height);
        const rgba = pixels.data;
        for (let k = 0; k < rgba.length; k += 4) {
            const gray = 77*rgba[k] + 150*rgba[k+1] + 29*rgba[k+2];
            rgba[k+3] = gray + 128 < 128*256 ? 140 : 0;
            rgba[k] = 255;
            rgba[k+1] = 53;
            rgba[k+2] = 77;
        }
        c.putImageData(pixels,0,0);
        maskLayer = layer;
        if (selected === i) renderPhoto();
    }

    function paintPhoto(element, lenses, showOverlay) {
        element.width = run.width;
        element.height = run.height;
        const c = element.getContext("2d");
        if (!lenses.every(img => img.naturalWidth)) {
            c.textAlign = "center";
            c.fillStyle = "#bbb";
            c.font = run.width/24 + "px system-ui";
            c.fillText(lenses.some(img => !img.complete) ? "Loading…" : "Photo unavailable",run.width/2,run.height/2);
            return;
        }
        const w = run.width / lenses.length;
        lenses.forEach((img,i) => c.drawImage(img,i*w,0,w,run.height));
        if (get("mask").checked && maskView === selected && maskLayer) c.drawImage(maskLayer,0,0);
        if (inspector.searching && !showOverlay) {
            c.fillStyle = "#ff354dbd";
            const size = Math.max(2,run.width/240);
            for (const {sample, id} of observations[selected] || []) {
                if (cloud.visible(id,minimum)) c.fillRect(sample.x-size/2,sample.y-size/2,size,size);
            }
        }
        if (!showOverlay) { inspector.mark(c); return; }
        const radius = element === get("preview") ? Math.max(3,run.width/330) : 2.5;
        c.fillStyle = "#ff354d";
        c.strokeStyle = "#64d5b0";
        c.lineWidth = radius*.52;
        for (const {sample: {x,y,u,v}, id} of observations[selected] || []) {
            if (!cloud.visible(id,minimum)) continue;
            c.beginPath();
            c.arc(x,y,radius*.78,0,Math.PI*2);
            c.fill();
            c.beginPath();
            c.arc(u,v,radius*1.4,0,Math.PI*2);
            c.stroke();
        }
        inspector.mark(c);
    }
    function renderPhoto() {
        const hasMask = masks[selected]?.length > 0;
        get("mask-toggle").hidden = get("large-mask-toggle").hidden = !hasMask;
        get("no-mask").hidden = hasMask;
        if (hasMask && get("mask").checked && maskView !== selected) {
            const i = selected, id = ++maskGeneration;
            loadMask(i,id).catch(() => {
                if (maskView !== i || id !== maskGeneration) return;
                maskView = -1;
                if (selected === i) live?.error("Could not read this mask.");
            });
        }
        const show = views[selected].registered && get("overlay").checked;
        for (const key of document.querySelectorAll(".key")) key.hidden = !show;
        paintPhoto(get("preview"), images[selected], show);
        if (dialog.open) paintPhoto(get("large"), images[selected], show);
    }
    let loadingView = -1;
    async function fetchObservations(i) {
        if (loadingView === i) return;
        loadingView = i;
        get("observations").textContent = "Loading…";
        get("sensor-counts").hidden = true;
        try {
            const data = new DataView(await live.samples(i));
            if (loadingView !== i || selected !== i) return;
            // Retain only the selected view's full image-space observations.
            observations.fill(null);
            const rows = observations[i] = [];
            const wide = cloudStride(views) === 32;
            for (let k = 0; k < data.byteLength; k += wide ? 32 : 28) {
                const sample = {x:data.getFloat32(k,true), y:data.getFloat32(k+4,true),
                                u:data.getFloat32(k+8,true), v:data.getFloat32(k+12,true),
                                sensor:wide ? data.getUint32(k+16,true) : data.getUint16(k+16,true)};
                const count = wide ? data.getUint32(k+20,true) : data.getUint16(k+18,true);
                rows.push({sample, count, id:data.getUint32(k+(wide ? 24 : 20),true)});
            }
            measure(i);
            if (get("overlay").checked || inspector.active) renderPhoto();
        } catch (error) {
            if (selected === i) live.error(error.message);
        } finally {
            if (loadingView === i) loadingView = -1;
        }
    }
    if (live && !draft) observations.fill(null);
    function measure(i) {
        if (previewing) {
            get("observations").textContent = "Loading full detail…";
            get("sensor-counts").hidden = true;
            return;
        }
        if (!observations[i]) {
            fetchObservations(i);
            return;
        }
        const view = views[i];
        const visible = observations[i].filter(o => cloud.visible(o.id,minimum));
        get("observations").textContent = number(visible.length) + " observations";
        const multi = rig && run.sensors.length > 1 && view.registered;
        get("sensor-counts").hidden = !multi;
        if (multi) {
            const counts = run.sensors.map(() => 0);
            for (const {sample} of visible) counts[sample.sensor]++;
            get("sensor-counts").textContent = counts.map((n,j) => "Lens " + (j+1) + " · " + number(n)).join("     /     ");
        }
    }
    let activeCut, activeThumb;
    function markActive(old, current) {
        if (old && old !== current) {
            old.tabIndex = -1;
            pressed(old,false);
        }
        current.tabIndex = 0;
        pressed(current,true);
        return current;
    }
    function select(i) {
        selected = i;
        syncFrame(i);
        const view = views[i];
        if (cuts.children.length) {
            const current = cuts.children[cutAt(i)];
            activeCut = markActive(activeCut, current);
            get("crossing").textContent = current.title;
            reveal(cuts, current);
        }
        activeThumb = markActive(activeThumb, thumbnails[i]);
        requestPhoto(i);
        reveal(film, film.children[i]);
        get("filename").textContent = get("large-title").textContent = view.name;
        get("position").textContent = live ? "Frame " + (i+1) + " of " + views.length : (i+1) + " / " + views.length;
        measure(i);
        inspector.update();
        live?.onSelection?.();
        get("reason").hidden = draft || view.registered;
        get("reason").textContent = "Unregistered · " + (view.reason || "No reason recorded");
        get("overlay-controls").hidden = get("large-toggle").hidden = !view.registered;
        renderPhoto();
        redraw();
    }
    support.onchange = () => {
        if (previewing) return;
        // Keep the cut pinned while stepping through photos of a track.
        if (support.value === "cut") {
            const cut = cutAt(selected);
            minimum = {cut};
            crossingOption.text = "Cut " + range(cut, cut+1);
        } else {
            crossingOption.text = "Cut · 3+";
            previousSupport = support.value;
            minimum = support.value === "strict" ? "strict" : Number(support.value);
        }
        inspector.filter(minimum);
        const count = cloud.count(minimum);
        save.disabled = count === 0;
        if (saveGround) saveGround.disabled = save.disabled;
        get("count").textContent = number(count) + " points";
        support.title = support.selectedOptions[0].title || "Filter by supporting frames";
        select(selected);
    };
    for (const name of ["overlay","mask"]) {
        for (const id of [name,"large-"+name]) get(id).onchange = event => {
            get("large-"+name).checked = get(name).checked = event.target.checked;
            renderPhoto();
        };
    }
    get("previous").onclick = () => select((selected + views.length - 1) % views.length);
    get("next").onclick = () => select((selected+1) % views.length);
    get("expand-photo").onclick = event => {
        if (inspector.searching && event.target === get("preview") && event.detail && !event.shiftKey) {
            inspector.fromImage(event,minimum);
            return;
        }
        get("large").classList.remove("native");
        dialog.showModal();
        renderPhoto();
    };
    get("large").onclick = e => {
        const x = e.offsetX/e.target.clientWidth, y = e.offsetY/e.target.clientHeight;
        if (e.target.classList.toggle("native")) {
            const scroll = get("large-scroll");
            scroll.scrollTo(x*run.width-scroll.clientWidth/2, y*run.height-scroll.clientHeight/2);
        }
    };
    get("dismiss").onclick = () => dialog.close();
    document.addEventListener("keydown", e => {
        if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || document.querySelector("dialog[open]") ||
            e.target.matches("input, select, textarea, #scene, #cuts button")) return;
        if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
        e.preventDefault();
        const next = Math.max(0, Math.min(views.length-1,selected + (e.key === "ArrowLeft" ? -1 : 1)));
        pick(next,e);
        if (film.contains(e.target)) film.children[next].focus({preventScroll:true});
    });
    const syncFrame = setupPulse({run, draft, live, points, crossing, select, registered, stages});
    if (views.length) {
        select(selected);
        new ResizeObserver(() => {
            reveal(film,film.children[selected],true);
            if (cuts.children.length) reveal(cuts,cuts.children[cutAt(selected)],true);
        }).observe(film);
    } else get("overlay-controls").hidden = true;
    return {
        select,
        complete(bytes) {
            if (bytes.byteLength !== 4*views.length + points.length*cloudStride(views)) {
                throw new Error("The point count differs from the saved run.");
            }
            // Keep the inspector's object and current orbit. Sampled point
            // IDs must never reach the track endpoint or the PLY exporter.
            Object.assign(cloud, makeCloud(run, bytes, rotation), {samples:observations});
            live.geometry = bytes;
            previewing = false;
            const fitAll = frame === whole;
            across[1] = bounds(horizontal)[1];
            along[1] = bounds(vertical)[1];
            whole = framing(1);
            if (fitAll) frame = whole;
            support.disabled = get("pick-point").disabled = false;
            save.disabled = false;
            if (saveGround) saveGround.disabled = false;
            support.onchange();
        },
        get selected() { return selected; },
        get pinnedCut() { return minimum.cut; },
        isolateCut() {
            if (previewing) return;
            support.value = minimum.cut === cutAt(selected) ? previousSupport : "cut";
            support.onchange();
        },
        reference(path) {
            referencePath = path?.frames.map(item => item && local(item.p));
            redraw();
        },
        updateMasks(next) {
            masks = next;
            maskView = -1;
            maskLayer = null;
            renderPhoto();
        },
        highlight(first,last) {
            if (!live?.canRepair) return;
            for (const [i,bar] of [...cuts.children].entries()) {
                bar.classList.toggle("in-gap", i+2 >= first && i+2 <= last+1);
            }
            for (const [i,thumb] of [...film.children].entries()) {
                thumb.classList.toggle("in-gap", i+1 >= first && i+1 <= last);
            }
        }
    };
}

const packed = JSON.parse(get("data").textContent);
get("data").remove();
if (packed) showRun(packed);
