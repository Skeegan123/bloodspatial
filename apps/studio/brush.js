"use strict";

// Retain the original mask alpha once and replay small stroke paths on Undo.
// The server accepts one byte per working pixel and creates new files per lens.
function connectBrush({width, height, modes, frame, save, generate}) {
    const dialog = get("brush-dialog");
    const canvas = get("brush");
    const context = canvas.getContext("2d");
    const mask = document.createElement("canvas");
    const pen = mask.getContext("2d", {willReadFrequently:true});
    const cursor = get("cursor");
    let current, original, lenses, strokes, stroke, generation = 0;
    let busy = false;
    const names = {accurate:"Accurate", balanced:"Balanced", fast:"Fast preview",
                   sam:"SAM 2.1 + DINO", x5:"X5 seam recovery"};
    for (const mode of modes) get("mask-mode").add(new Option(names[mode],mode));
    get("automatic").hidden = !modes.length;
    get("mask-mode").onchange = () => {
        const mode = get("mask-mode").value;
        get("mode-note").textContent = mode === "sam"
            ? "Requires the local Spirula CLI and downloaded SAM and DINO models."
            : mode === "x5" ? "Uses both calibrated lenses. Try 14 px at 1024 px. Check furniture for false positives."
            : mode === "fast" ? "Fast preview can miss parts of a person. Check the result before solving."
            : "Uses Apple Vision on this Mac. Leave padding blank for automatic expansion.";
    };
    get("mask-mode").onchange();
    function message(text) {
        get("mask-error").textContent = text;
        get("mask-error").hidden = !text;
    }
    function switchTab(automatic) {
        get("brush-pane").hidden = automatic;
        get("automatic-pane").hidden = !automatic;
        pressed(get("automatic"),automatic);
        pressed(get("manual"),!automatic);
        message("");
    }
    get("manual").onclick = () => switchTab(false);
    get("automatic").onclick = () => switchTab(true);
    function enabled() {
        const empty = !strokes?.length;
        get("save-mask").disabled = get("undo").disabled = busy || empty;
        get("generate").disabled = get("brush-discard").disabled = busy;
    }
    function dirty() {
        return busy || (strokes.length && !confirm("Discard the unsaved brush strokes?"));
    }
    get("brush-discard").onclick = () => { if (!dirty()) dialog.close(); };
    dialog.oncancel = e => { if (dirty()) e.preventDefault(); };
    window.addEventListener("beforeunload", event => {
        if (dialog.open && strokes.length) {
            event.preventDefault();
            event.returnValue = true;
        }
    });
    dialog.onclose = () => {
        generation++;
        original = lenses = stroke = null;
        cursor.hidden = true;
        mask.width = canvas.width = 0;
    };
    const decode = async url => {
        const img = new Image();
        img.src = url;
        await img.decode();
        return img;
    };
    function draw(images, target) {
        const w = width / images.length;
        images.forEach((img,i) => target.drawImage(img,i*w,0,w,height));
    }
    function render() {
        draw(lenses, context);
        context.globalAlpha = .57;
        context.drawImage(mask,0,0);
        context.globalAlpha = 1;
    }
    get("edit-mask").onclick = async () => {
        current = frame();
        const id = ++generation;
        strokes = [];
        enabled();
        switchTab(false);
        get("brush-title").textContent = "Edit mask · Frame " + (current.i+1);
        canvas.width = mask.width = width;
        canvas.height = mask.height = height;
        dialog.showModal();
        try {
            const [photos,masks] = await Promise.all([current.photos,current.masks].map(row => Promise.all(row.map(decode))));
            if (generation !== id) return;
            lenses = photos;
            pen.fillStyle = "#fff";
            pen.fillRect(0,0,width,height);
            if (masks.length) {
                if (masks.some(img => img.naturalWidth !== width/masks.length || img.naturalHeight !== height)) {
                    throw new Error("Mask dimensions must match the working lens resolution.");
                }
                draw(masks, pen);
            }
            original = pen.getImageData(0,0,width,height);
            const rgba = original.data;
            for (let k = 0; k < rgba.length; k += 4) {
                rgba[k+3] = 255 - ((77*rgba[k]+150*rgba[k+1]+29*rgba[k+2]+128)>>8);
                rgba[k] = 255;
                rgba[k+1] = 43;
                rgba[k+2] = 74;
            }
            pen.putImageData(original,0,0);
            render();
        } catch (error) {
            if (id === generation) message("Could not load the source image and mask. " + error.message);
        }
    };

    function tool(exclude) {
        pressed(get("exclude"), exclude);
        pressed(get("restore"), !exclude);
    }
    get("exclude").onclick = () => tool(true);
    get("restore").onclick = () => tool(false);
    const diameter = () => Number(get("diameter").value);
    get("diameter").max = Math.min(512, Math.floor(height / 2));
    get("diameter").value = Math.max(10, Math.round(height / 16));
    get("diameter").oninput = () => { get("size").value = diameter() + " px"; };
    get("diameter").oninput();
    function coordinates(event) {
        const rect = canvas.getBoundingClientRect();
        cursor.hidden = false;
        cursor.style.width = cursor.style.height = diameter()*rect.width/width + "px";
        const holder = get("painting").getBoundingClientRect();
        cursor.style.left = event.clientX - holder.left + "px";
        cursor.style.top = event.clientY - holder.top + "px";
        return [(event.clientX - rect.left)*width/rect.width, (event.clientY - rect.top)*height/rect.height];
    }
    function segment(path, a, b) {
        pen.globalCompositeOperation = path.exclude ? "source-over" : "destination-out";
        pen.strokeStyle = pen.fillStyle = "#ff354d";
        pen.lineWidth = path.diameter;
        pen.lineCap = "round";
        pen.beginPath();
        if (b) {
            pen.moveTo(...a);
            pen.lineTo(...b);
            pen.stroke();
        } else {
            pen.arc(...a,path.diameter/2,0,2*Math.PI);
            pen.fill();
        }
    }
    canvas.onpointerdown = e => {
        if (!original || busy || stroke || e.button !== 0) return;
        canvas.setPointerCapture(e.pointerId);
        stroke = {exclude:active(get("exclude")), diameter:diameter(), points:[coordinates(e)]};
        strokes.push(stroke);
        segment(stroke,stroke.points[0]);
        render();
        enabled();
    };
    canvas.onpointermove = e => {
        const point = coordinates(e);
        if (!stroke || !canvas.hasPointerCapture(e.pointerId)) return;
        segment(stroke,stroke.points.at(-1),point);
        stroke.points.push(point);
        render();
    };
    canvas.onpointerleave = () => { cursor.hidden = true; };
    canvas.onlostpointercapture = () => { stroke = null; };
    get("undo").onclick = () => {
        if (stroke || !strokes.length) return;
        strokes.pop();
        pen.putImageData(original,0,0);
        for (const path of strokes) {
            segment(path,path.points[0]);
            for (let i = 1; i < path.points.length; i++) segment(path,path.points[i-1],path.points[i]);
        }
        render();
        enabled();
    };
    dialog.onkeydown = e => {
        if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z" && !get("brush-pane").hidden) {
            get("undo").click();
            e.preventDefault();
        }
    };
    async function publish(task) {
        busy = true;
        enabled();
        message("");
        try {
            await task();
            dialog.close();
        } catch (error) {
            message(error.message);
        } finally {
            busy = false;
            enabled();
        }
    }
    get("save-mask").onclick = () => publish(async () => {
        const pixels = pen.getImageData(0,0,width,height).data;
        const values = new Uint8Array(width*height);
        for (let i = 0; i < values.length; i++) values[i] = 255 - pixels[4*i+3];
        await save(current.i, current.source, values);
    });
    get("automatic-pane").onsubmit = e => {
        e.preventDefault();
        if (dirty()) return;
        const mode = get("mask-mode").value;
        const padding = get("padding").value === "" ? null : get("padding").valueAsNumber;
        publish(() => generate({kind:"mask", source:current.source, mode, padding}));
    };
}
