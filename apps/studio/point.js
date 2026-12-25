"use strict";

// Resolve one visible landmark at a time. Live projects need only the small
// observation list for that point, even for a long walk.
function makePointInspector(cloud, run, live, frame, select, refresh) {
    const canvas = get("scene"), preview = get("preview");
    const open = get("pick-point"), panel = get("landmark");
    const prev = get("landmark-prev"), next = get("landmark-next");
    const label = get("landmark-label"), info = get("landmark-info");
    const rig = run.model === "rig";
    const error = o => rig ? o.error_deg : Math.hypot(o.x-o.u,o.y-o.v);
    const format = value => number(value,3,rig ? "°" : " px");
    let requestId = 0, point = -1, frames = [], samples = [];
    open.hidden = !cloud.length;

    function update() {
        if (point < 0) return;
        const observation = samples.find(o => o.i === frame());
        const lens = rig && run.sensors.length > 1 && observation ? " · Lens " + (observation.sensor+1) : "";
        info.textContent = "Frame " + (frame()+1) + lens +
            (observation ? " · " + format(error(observation)) : " · No observation");
    }
    function mode(enabled) {
        requestId++;
        point = -1;
        frames = [];
        samples = [];
        open.hidden = enabled || !cloud.length;
        panel.hidden = !enabled;
        canvas.classList.toggle("picking",enabled);
        preview.classList.toggle("picking",enabled);
        next.hidden = prev.hidden = true;
        label.textContent = "Pick a point";
        info.textContent = "Click the cloud or a feature in the photo";
        for (const thumb of get("film").children) thumb.classList.remove("in-track");
        refresh();
    }
    open.onclick = () => { mode(true); canvas.focus({preventScroll:true}); };
    get("landmark-close").onclick = () => { mode(false); open.focus({preventScroll:true}); };
    document.addEventListener("keydown", event => {
        if (!cloud.length || event.defaultPrevented || event.metaKey || event.altKey || event.ctrlKey ||
            event.target.matches("input,select,textarea") || document.querySelector("dialog[open]")) return;
        if (event.key === "Escape" && !panel.hidden) get("landmark-close").click();
        else if (event.key.toLowerCase() === "p") (panel.hidden ? open : get("landmark-close")).click();
    });
    prev.onclick = () => select(frames.findLast(i => i < frame()) ?? frames.at(-1));
    next.onclick = () => select(frames.find(i => i > frame()) ?? frames[0]);

    async function choose(id) {
        mode(true);
        if (id < 0) {
            info.textContent = "No point nearby. Try zooming in.";
            return;
        }
        const ticket = requestId;
        info.textContent = "Reading observations…";
        try {
            const rows = live ? await live.track(id) : run.points[id].obs;
            if (ticket !== requestId) return;
            point = id;
            samples = rows;
            frames = [...new Set(rows.map(o => o.i))].sort((a,b) => a-b);
            const rms = Math.sqrt(rows.reduce((sum,o) => sum + error(o)**2,0) / rows.length);
            label.textContent = "Point " + number(id+1) + " · " + frames.length + " views · " + format(rms) + " RMS";
            next.hidden = prev.hidden = frames.length < 2;
            for (const i of frames) get("film").children[i].classList.add("in-track");
            select(frames.reduce((a,b) => Math.abs(a-frame()) <= Math.abs(b-frame()) ? a : b));
        } catch (err) {
            if (ticket === requestId) info.textContent = "Could not read this point. " + err.message;
        }
    }

    function ring(ctx, x, y, radius) {
        ctx.beginPath();
        ctx.arc(x,y,radius,0,2*Math.PI);
        ctx.lineWidth = radius*.54;
        ctx.strokeStyle = "#101011";
        ctx.stroke();
        ctx.lineWidth = radius*.28;
        ctx.strokeStyle = "#64d5b0";
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(x,y,radius*.24,0,2*Math.PI);
        ctx.fillStyle = "#ff354d";
        ctx.fill();
    }

    return {
        get active() { return !panel.hidden; },
        get searching() { return !panel.hidden && point < 0; },
        update,
        filter(minimum) {
            if (!panel.hidden && (point < 0 || !cloud.visible(point, minimum))) mode(true);
        },
        fromCloud(event) {
            const ratio = canvas.width/canvas.clientWidth;
            choose(cloud.pick(event.offsetX*ratio,event.offsetY*ratio,10*ratio));
        },
        fromImage(event, minimum) {
            const bounds = preview.getBoundingClientRect();
            const scale = Math.min(bounds.width/run.width,bounds.height/run.height);
            const left = bounds.left+(bounds.width-scale*run.width)/2;
            const top = bounds.top+(bounds.height-scale*run.height)/2;
            let id = -1, best = 10;
            for (const row of cloud.samples[frame()] || []) {
                if (!cloud.visible(row.id, minimum)) continue;
                const x = left + row.sample.x*scale;
                const y = top + row.sample.y*scale;
                const d = Math.hypot(x-event.clientX,y-event.clientY);
                if (d < best) { best = d; id = row.id; }
            }
            choose(id);
        },
        draw(ctx, project, cameras) {
            if (point < 0) return;
            ctx.save();
            const [x,y] = project(cloud.coords.map(c => c[point]));
            for (const cam of cameras) {
                if (!frames.includes(cam.i)) continue;
                const [cx,cy] = project(cam.xyz);
                ctx.beginPath();
                ctx.moveTo(x,y);
                ctx.lineTo(cx,cy);
                ctx.lineWidth = cam.i === frame() ? 2 : 1;
                ctx.strokeStyle = cam.i === frame() ? "#ff354d" : "#64d5b0b0";
                ctx.stroke();
            }
            ring(ctx,x,y,8);
            ctx.restore();
        },
        mark(ctx) {
            for (const o of samples) {
                if (o.i !== frame()) continue;
                const scale = Math.min(ctx.canvas.clientWidth/run.width,ctx.canvas.clientHeight/run.height);
                ring(ctx,o.x,o.y,Math.max(6,9/(scale || 1)));
            }
        }
    };
}
