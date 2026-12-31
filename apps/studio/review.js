"use strict";

// The ends naturally have fewer tracks. Rank interior cuts only and leave
// space between suggestions so one valley doesn't occupy the whole list.
function lowestCuts(support, overlap) {
    const margin = Math.min(Math.max(3, overlap || 3), Math.floor((support.length-1)/2));
    const sorted = support.map((_, i) => i)
        .filter(i => i >= margin && i < support.length-margin)
        .sort((a,b) => support[a]-support[b]);
    const cuts = [];
    for (const i of sorted) {
        if (cuts.every(j => Math.abs(i-j) >= 6)) cuts.push(i);
        if (cuts.length === 3) break;
    }
    return cuts;
}

function pathViewer(view) {
    const chart = get("path-delta");
    const overlay = get("show-path");
    const peak = get("path-peak");
    const percent = fraction => number(100*fraction,3,"%");
    let path;
    function show() {
        view.reference(overlay.checked && get("paths").getClientRects().length ? path : null);
    }
    function select(i) {
        if (path && i >= 0 && i < path.frames.length && i !== view.selected) view.select(i);
    }
    function draw() {
        if (!path || !chart.clientWidth) return;
        const n = path.frames.length;
        const item = path.frames[view.selected];
        const frame = "Frame " + (view.selected+1);
        const value = item ? percent(item.fraction) + " · " + number(item.angle,3,"°") : "No shared pose";
        get("path-frame").textContent = frame;
        get("path-value").textContent = value;
        chart.setAttribute("aria-valuenow",view.selected+1);
        chart.setAttribute("aria-valuetext",frame + " · " + value);
        const ratio = Math.min(devicePixelRatio||1,2);
        const w = chart.width = Math.round(chart.clientWidth*ratio);
        const h = chart.height = Math.round(chart.clientHeight*ratio);
        const ctx = chart.getContext("2d");
        const top = Math.max(1e-5,path.frames[path.peak].fraction);
        const dx = w/n;
        for (const [i,match] of path.frames.entries()) {
            const size = match ? Math.max(ratio,match.fraction*(h-3*ratio)/top) : 0;
            ctx.fillStyle = i === view.selected ? "#ff354d" : "#a4a4afbc";
            ctx.fillRect(Math.round(dx*i),h-size,Math.max(1,Math.ceil(dx)-ratio),size);
        }
        ctx.fillStyle = "#ff354d";
        ctx.fillRect(Math.round(dx*(view.selected+.5)-ratio),0,2*ratio,h);
    }
    new ResizeObserver(() => { draw(); show(); }).observe(chart);
    chart.onpointerdown = e => {
        if (path) select(Math.floor(e.offsetX*path.frames.length/chart.clientWidth));
    };
    chart.onkeydown = e => {
        if (path && ["Home","End","ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key)) {
            e.preventDefault();
            select(e.key === "Home" ? 0 : e.key === "End" ? path.frames.length-1 :
                view.selected + (e.key === "ArrowLeft" || e.key === "ArrowDown" ? -1 : 1));
        }
    };
    overlay.onchange = show;
    peak.onclick = () => select(path.peak);
    function update(next) {
        path = next;
        get("paths").hidden = !path;
        if (path) {
            const max = path.frames[path.peak].fraction;
            peak.disabled = max < 1e-10;
            peak.textContent = peak.disabled ? "Centers agree" : "Peak · Frame " + (path.peak+1);
            peak.title = "Maximum shift " + percent(max) + " of the current path span";
            get("path-fit").textContent = "RMS " + percent(path.rms) + " of span · " + path.count + " shared frames";
            chart.setAttribute("aria-valuemax",path.frames.length);
        }
        show();
        draw();
    }
    return {update,draw};
}

function setupReview(view, runId, run, canRepair, setGap) {
    const tab = document.querySelector("[data-tab=review]");
    const compare = get("compare");
    const state = get("review-state");
    const repair = get("review-repair");
    const isolate = get("review-isolate");
    isolate.onclick = view.isolateCut;
    const paths = pathViewer(view);
    const n = run.views.length;
    const cutName = i => (i+1) + " → " + (i+2);
    const currentCut = () => Math.max(0, view.selected-1);
    let current, previous, shownOverlap, loading = 0;
    const buttons = new Map();

    function list(options) {
        const id = compare.value;
        compare.replaceChildren(new Option("Current run only",""));
        for (const o of options) {
            if (Number(o.value) >= 0 && Number(o.value) !== runId) compare.add(new Option(o.text, o.value));
        }
        compare.value = id;
        get("compare-label").hidden = compare.options.length === 1;
    }

    function draw() {
        if (!current || get("review").hidden) return;
        paths.draw();
        const overlap = get("overlap").valueAsNumber;
        if (!Object.is(overlap,shownOverlap)) {
            shownOverlap = overlap;
            buttons.clear();
            get("review-cuts").replaceChildren();
            for (const i of lowestCuts(current.crossing3,overlap)) {
                const button = add(get("review-cuts"),"button",cutName(i));
                add(button,"span",number(current.crossing3[i])+" tracks");
                button.onclick = () => view.select(i+1);
                buttons.set(i,button);
            }
        }
        const i = currentCut();
        for (const [cut, button] of buttons) pressed(button, cut === i);
        get("review-selected").textContent = "Frames " + cutName(i);
        const pinned = view.pinnedCut === i;
        pressed(isolate, pinned);
        isolate.disabled = get("support").disabled || (!pinned && current.crossing3[i] === 0);
        isolate.textContent = pinned ? "Restore previous filter" :
            "Isolate " + number(current.crossing3[i]) + " crossing tracks";
        // One-based inclusive interval. Include the two frames at the cut,
        // then up to two neighbors on either side within the local budget.
        const side = Math.min(2, 31-overlap);
        const first = Math.max(overlap+1,i+1-side);
        const last = Math.min(n-overlap,i+2+side);
        repair.hidden = !canRepair;
        repair.disabled = !Number.isInteger(overlap) || overlap < 3 || side < 0 || first > i+1 || last < i+2;
        repair.title = repair.disabled ? "Leave enough frames for the overlap on each side" :
            "Select frames " + first + "–" + last + " in Repair";
        repair.onclick = () => setGap(first,last);

        const details = get("review-measures");
        details.replaceChildren();
        const table = add(details,"table");
        const head = add(table,"tr");
        add(head,"th","Measure");
        if (previous) add(head,"th","Reference");
        add(head,"th","Current");
        function row(label, read, digits = 0, suffix = "") {
            const line = add(table,"tr");
            add(line,"td",label);
            if (previous) add(line,"td",number(read(previous),digits,suffix));
            add(line,"td",number(read(current),digits,suffix));
        }
        row("Across cut",s => s.crossing3[i]);
        row("In frame "+(view.selected+1),s => s.observed3[view.selected]);
        if (run.repair) {
            const left = run.repair.left_frames-1;
            const right = left + run.repair.inserted_frames;
            row("Min in repair",s => Math.min(...s.crossing3.slice(left,right+1)));
        }
        row("Registered",s => s.registered);
        row("Tracks in 3+ views",s => s.tracks3);
        row("Strict tracks",s => s.strict);
        row("Coverage · cells",s => s.grid3);
        row("Sparse points",s => s.points);
        row("Median error",s => s.median,3,"°");
        row("95th percentile",s => s.p95,3,"°");
        if (current.suspect || previous?.suspect) add(details,"p","Check the scale warning before comparing these runs.","warning");
        if (previous && current.raw !== previous.raw) add(details,"p","One run includes unfiltered tracks.","warning");
    }

    async function load(jump) {
        const id = ++loading;
        state.className = "";
        state.textContent = "Reading track support…";
        previous = null;
        paths.update(null);
        draw();
        try {
            const [activeRun, other] = await Promise.all([
                current || request("summary/"+runId), compare.value ? request("summary/"+compare.value) : null
            ]);
            if (id !== loading) return;
            current = activeRun;
            previous = other;
            const path = other && compareCameraPaths(run.views,other.poses);
            paths.update(path);
            get("review-details").hidden = false;
            state.textContent = other && !path ? "Path comparison needs shared, distinct camera positions." : "";
            draw();
            if (jump && get("review").getClientRects().length) jumpToWeakest();
        } catch (error) {
            if (id !== loading) return;
            state.className = "warning";
            state.textContent = error.message;
        }
    }
    let jumpOnOpen = false;
    function jumpToWeakest() {
        if (buttons.size) buttons.values().next().value.click();
        get("review").closest(".report").scrollIntoView({block:"start"});
    }
    tab.addEventListener("click", () => {
        if (!current) load(jumpOnOpen);
        else {
            draw();
            if (jumpOnOpen) jumpToWeakest();
        }
        jumpOnOpen = false;
    });
    get("overlap").addEventListener("input",draw);
    compare.onchange = () => load(false);
    const shortcut = add(get("spans"),"button","Lowest support","review");
    shortcut.onclick = () => {
        jumpOnOpen = true;
        tab.click();
    };
    return {draw, list};
}
