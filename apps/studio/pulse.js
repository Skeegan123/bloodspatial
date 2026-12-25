"use strict";

// A compact overview of the saved solution. The active job can be a different
// reconstruction, so its live counters stay separate from the displayed cloud.
function setupPulse({run, draft, live, points, crossing, select, registered, stages}) {
    const body = document.body, aside = document.querySelector("aside");
    const n = run.views.length, rig = run.model === "rig", total = points.length;
    const text = (id, value) => { get(id).textContent = value; };
    const reportTab = name => document.querySelector('[data-tab="' + name + '"]');
    const usable = registered.length;
    const omitted = run.walk?.omitted?.length || 0, requested = n+omitted;
    const label = draft ? "Ready" : run.suspect_scale ? "Check scale" :
        usable !== n ? "Partial" : omitted ? "Saved walk" : run.repair ? "Repaired" : "Complete";
    text("phase-state",label);
    text("phase-meta",rig ? (run.sensors.length === 2 ? "Dual lens" : run.sensors.length + (run.sensors.length === 1 ? " lens" : " lenses")) : "Perspective");
    text("phase-title",draft ? "Frames imported" : run.repair ? "Gap repair" : "Camera alignment");
    get("fraction").style.width = (n && !draft ? 100*usable/requested : 0) + "%";
    get("fraction").parentElement.hidden = !!draft;
    text("phase-caption",draft ? number(n)+" source frames" : number(usable)+" of "+number(requested)+" positions registered"+(omitted ? " · "+number(omitted)+" omitted" : ""));
    const models = rig ? [...new Set(run.sensors.map(s => s.model === "mei" ? "Mei fisheye" : s.model))] : ["Perspective"];
    text("projection",models.join(" / "));
    if (!live) text("file-state","Offline snapshot");
    if (omitted) text("coverage",number(usable)+" registered · "+number(omitted)+" omitted");
    if (draft) text("renderer-label","Source frames");
    const pipeline = get("pipeline-rows"), stats = get("reconstruction-stats");
    function stage(name,value,failed=false) {
        const row = add(pipeline,"div",undefined,"step"+(failed ? " needs-review" : ""));
        add(row,"span",failed ? "!" : "✓");
        add(row,"span",name);
        add(row,"b",value);
    }
    stage("Source positions",number(requested));
    const masks = run.views.filter(v => v.masks?.length).length;
    if (masks) stage("Masked positions",number(masks));
    if (!draft) {
        if (run.pairs.length) stage(rig ? "Position pairs tested" : "Image pairs tested",number(run.pairs.length));
        stage("Aligned positions",number(usable),usable !== n);
        if (run.walk?.transforms) stage("Joined sections",number(run.walk.transforms.length));
        if (run.ground) stage("Grid alignment",run.ground.walls ? "Floor + walls" : "Floor");

        stat(stats,"Sparse points",number(total));
        if (Number.isFinite(run.tracks3)) {
            const share = total ? " · " + number(run.tracks3*100/total,1,"%") : "";
            stat(stats,"3+ views",number(run.tracks3)+share);
        }
        const unit = rig ? "°" : " px";
        stat(stats,rig ? "Median ray error" : "Median error",number(rig ? run.median_deg : run.median_px,3,unit));
        stat(stats,"95th percentile",number(rig ? run.p95_deg : run.p95_px,3,unit));
    } else {
        stat(stats,"Lens resolution",number(run.width/run.sensors.length)+" × "+number(run.height));
        stat(stats,"Lenses",run.sensors.length);
    }
    get("timing-link").hidden = !!draft || !stages.length;
    const cuts = !draft && rig && n > 1;
    get("signal").hidden = get("show-cuts").hidden = !cuts;
    if (cuts) {
        // Reduce each bin to its minimum so a one-frame drop remains visible.
        const bins = Math.min(300,n-1);
        const samples = Array.from({length:bins},(_,i) => {
            let v = Infinity;
            for (let j=Math.floor(i*(n-1)/bins); j<Math.floor((i+1)*(n-1)/bins); j++)
                v = Math.min(v,crossing[j]);
            return v;
        });
        const peak = Math.max(1,...samples);
        const line = samples.map((v,i) => (i ? "L" : "M") + (300*i/Math.max(1,bins-1)).toFixed(1) +
            " " + (51-46*v/peak).toFixed(1)).join("");
        get("signal-line").setAttribute("d",line);
        get("signal-fill").setAttribute("d",line+"L300 54H0Z");
        text("signal-end",number(n));
    }
    const seek = get("seek"), go = get("goto");
    seek.max = go.max = n;
    text("total-frames","/ "+number(n));
    let next = null;
    seek.oninput = () => {
        if (next === null) next = requestAnimationFrame(() => {
            next = null;
            select(seek.valueAsNumber - 1);
        });
    };
    go.onchange = () => {
        const value = go.valueAsNumber;
        if (Number.isInteger(value) && value >= 1 && value <= n) select(value-1);
        else go.value = seek.value;
    };
    go.onkeydown = e => {
        if (e.key === "Escape") go.value = seek.value;
        if (e.key === "Enter" || e.key === "Escape") go.blur();
    };
    function syncFrame(index) {
        go.value = seek.value = index+1;
        if (cuts) text("signal-count",number(crossing[Math.max(0,index-1)])+" tracks");
    }
    const open = () => body.classList.remove("narrow");
    get("open-sidebar").onclick = open;
    get("collapse").onclick = () => body.classList.add("narrow");
    function focus(enabled) {
        body.classList.toggle("focus-mode",enabled);
        pressed(get("focus-scene"),enabled);
        get("scene").focus({preventScroll:true});
    }
    get("focus-scene").onclick = () => focus(!body.classList.contains("focus-mode"));
    document.addEventListener("keydown",e => {
        if (e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented || document.querySelector("dialog[open]") ||
            e.target.matches("input,textarea,select")) return;
        if (e.key.toLowerCase() === "z") get("focus-scene").click();
        if (e.key === "Escape") {
            if (!get("gesture-help").hidden) get("navigation-help").click();
            else if (body.classList.contains("focus-mode")) focus(false);
        }
    });
    get("navigation-help").onclick = () => {
        const help = get("gesture-help");
        help.hidden = !help.hidden;
        get("navigation-help").setAttribute("aria-expanded",!help.hidden);
    };
    function toggleCuts(show) {
        body.classList.toggle("with-cuts",show && cuts);
        pressed(get("show-cuts"),show && cuts);
        if (show && cuts) {
            const selected = get("cuts").querySelector('[aria-pressed=true]');
            if (selected) get("cuts").scrollLeft = selected.offsetLeft - get("cuts").clientWidth/2;
        }
    }
    get("show-cuts").onclick = () => toggleCuts(!active(get("show-cuts")));
    get("hide-frames").onclick = () => {
        const hidden = body.classList.toggle("strip-hidden");
        get("hide-frames").setAttribute("aria-expanded",!hidden);
    };
    function page(quality) {
        open();
        aside.classList.toggle("quality",quality);
        pressed(get("overview"),!quality && (!live || aside.dataset.panel === "inspect"));
        pressed(get("quality"),quality);
    }
    const overview = get("overview");
    for (const tab of document.querySelectorAll("[data-panel], #job-state")) {
        tab.addEventListener("click",() => page(false));
    }
    if (live) new MutationObserver(() => {
        if (aside.dataset.panel !== "inspect") {
            page(false);
            if (aside.dataset.panel === "repair") toggleCuts(get("action").value === "repair");
        }
    }).observe(aside,{attributes:true,attributeFilter:["data-panel"]});
    function inspect(tab) {
        if (live && aside.dataset.panel !== "inspect") overview.click();
        page(true);
        if (tab) reportTab(tab).click();
        aside.scrollTop = 0;
        if (tab === "timing" || tab === "summary" && !draft) {
            const report = get(tab).closest(".report");
            aside.scrollTop = report.getBoundingClientRect().top - aside.getBoundingClientRect().top - overview.offsetHeight;
        }
    }
    get("show-photo").onclick = () => inspect();
    get("quality").onclick = () => {
        inspect(live && !draft ? "review" : "summary");
        toggleCuts(true);
    };
    get("details-link").onclick = () => inspect("summary");
    get("timing-link").onclick = () => inspect("timing");
    reportTab("review").addEventListener("click",() => page(true));
    get("overview").addEventListener("click",() => {
        pressed(overview,true);
        toggleCuts(false);
        aside.scrollTop = 0;
    });
    return syncFrame;
}

// Section accelerometers measure an upward specific force at rest. Rotate
// those observations into the common walk frame before choosing display +Y down.
// A sideways camera or a camera pointing down does not define a level horizon.
function levelAxes(walk, fallback) {
    if (!walk?.inertial?.bundle?.accepted || !walk.transforms) return fallback;
    const sum = [0,0,0];
    let n = 0;
    for (const {section,gravity} of walk.inertial.observations || []) {
        const r = walk.transforms[section]?.r;
        if (r?.length !== 9 || gravity?.length !== 3 || !gravity.every(Number.isFinite)) continue;
        for (let i=0; i<3; i++) {
            sum[i] -= r[i*3]*gravity[0]+r[i*3+1]*gravity[1]+r[i*3+2]*gravity[2];
        }
        n++;
    }
    const length = Math.hypot(...sum);
    if (n < 2 || !(length/n > .98 && length/n < 1.02)) return fallback;
    const down = sum.map(v => v/length);
    const cross = ([a,b,c],[x,y,z]) => [b*z-c*y, c*x-a*z, a*y-b*x];
    let right = cross(down,fallback[2]);
    if (Math.hypot(...right) < .1) right = cross(down,fallback[0]);
    const norm = Math.hypot(...right);
    if (!(norm > .01)) return fallback;
    right = right.map(v => v/norm);
    return [right,down,cross(right,down)];
}

function cameraBadge(ctx, x, y, width, height, selected) {
    const label = number(selected+1);
    ctx.save();
    ctx.font = "500 12px ui-monospace, monospace";
    const w = Math.ceil(ctx.measureText(label).width) + 22;
    const left = Math.min(width-w-8,Math.max(8,x+12));
    const top = y > height-64 ? y-39 : y+12;
    ctx.fillStyle = "#141415ec";
    ctx.strokeStyle = "#ffffff91";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect(left,top,w,23,5);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = "#ff354d";
    ctx.beginPath();
    ctx.arc(left+8,top+11.5,2.5,0,2*Math.PI);
    ctx.fill();
    ctx.fillStyle = "white";
    ctx.textBaseline = "middle";
    ctx.textAlign = "left";
    ctx.fillText(label,left+15,top+12);
    ctx.restore();
}

function drawAxes(ctx, right, down, height) {
    ctx.save();
    ctx.translate(52,height-48);
    ctx.lineWidth = 1.6;
    for (const [axis,sign,color] of [[0,1,"#ff4d58"],[2,1,"#80bc89"],[1,-1,"#799fff"]]) {
        const x = 27*sign*right[axis], y = 27*sign*down[axis];
        ctx.strokeStyle = color;
        ctx.beginPath();
        ctx.moveTo(0,0);
        ctx.lineTo(x,y);
        ctx.stroke();
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.arc(x,y,4,0,2*Math.PI);
        ctx.fill();
    }
    ctx.fillStyle = "#f7f6f5";
    ctx.beginPath();
    ctx.arc(0,0,3,0,2*Math.PI);
    ctx.fill();
    ctx.restore();
}

function navigationTools(canvas, topView) {
    const nav = document.querySelector(".navigation");
    const help = get("navigation-help");
    const icon = (name, path) => {
        const button = add(nav,"button");
        button.title = name;
        button.setAttribute("aria-label", name);
        const ns = "http://www.w3.org/2000/svg";
        const svg = document.createElementNS(ns,"svg");
        svg.setAttribute("viewBox","0 0 24 24");
        const shape = document.createElementNS(ns,"path");
        shape.setAttribute("d",path);
        svg.append(shape);
        button.append(svg);
        return button;
    };
    const pan = icon("Pan with left drag","M7 12V5a1.5 1.5 0 0 1 3 0v5-7a1.5 1.5 0 0 1 3 0v7-6a1.5 1.5 0 0 1 3 0v7-4a1.5 1.5 0 0 1 3 0v7a7 7 0 0 1-7 7c-3 0-5-2-7-5l-3-5a2 2 0 0 1 3-1l2 2");
    const above = icon("Top view","m12 3 10 5-10 5L2 8z M2 12l10 5 10-5 M2 16l10 5 10-5");
    const orbit = add(nav,"button","Orbit");
    orbit.prepend(help.querySelector("svg"));
    orbit.title = "Orbit with left drag";
    help.textContent = "?";
    help.title = "Navigation controls";
    nav.prepend(orbit);
    nav.append(help);
    function setPan(enabled) {
        pressed(pan,enabled);
        pressed(orbit,!enabled);
        canvas.classList.toggle("panning",enabled);
    }
    pan.onclick = () => setPan(!active(pan));
    orbit.onclick = () => setPan(false);
    above.onclick = topView;
    get("pick-point").addEventListener("click",() => setPan(false));
    add(get("gesture-help"),"p","Double-click a point to center the orbit on it. Press Z for focus mode.");
    setPan(false);
    return {pan};
}

function updatePulseJob(job) {
    let card = get("live-progress");
    if (!job) {
        card?.remove();
        return;
    }
    if (!card) {
        card = add(get("progress"), "section", undefined, "progress-block");
        card.id = "live-progress";
        get("progress").prepend(card);
        const row = add(card, "div", undefined, "line eyebrow");
        add(row, "span", "Live");
        const log = add(row, "button", "View log");
        log.onclick = () => get("job-state").click();
        add(card, "h2");
        add(card, "div").id = "job-progress";
    }
    card.querySelector("h2").textContent = describeStage(job);
    const details = get("job-progress");
    const label = {features:"Frames",match:"Matched pairs",masking:"Masked frames"};
    details.replaceChildren();
    for (const [key,[done,total]] of Object.entries(job.progress)) {
        if (!Object.hasOwn(label,key) || !total || done >= total) continue;
        stat(details,label[key],number(done)+" / "+number(total));
        const meter = add(details,"progress");
        meter.setAttribute("aria-label",label[key]);
        meter.max = total;
        meter.value = done;
    }
    if (!details.childElementCount) add(details,"progress").setAttribute("aria-label",job.stage);
    stat(details,jobName(job),number(job.elapsed,1," s"));
}
