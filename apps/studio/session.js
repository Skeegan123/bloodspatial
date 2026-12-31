"use strict";

async function request(path, options = {}, binary = false) {
    const response = await fetch(path, options);
    if (!response.ok) {
        const error = await response.json();
        throw new Error(error.error || "Studio request failed");
    }
    return binary ? response.arrayBuffer() : response.json();
}
const binary = path => request(path,{},true);
const post = (path,data,raw = false) => request(path,{
    method: "POST",
    headers: {"X-BloodSpatial":"Studio","Content-Type":raw ? "application/octet-stream" : "application/json"},
    body: raw ? data : JSON.stringify(data)
});
const jobName = job => {
    const s = job.settings;
    if (s.kind === "repair") return "Repair " + s.first + "–" + s.last;
    if (s.kind === "brush") return "Edit mask · Frame " + s.frame;
    if (s.kind === "mask") return "Mask people · " + s.mode;
    return "Full reconstruction";
};
function describeStage(job) {
    const [phase,stage] = job.stage.split(" · ");
    const steps = {prepare:"Preparing",features:"Extracting features",match:"Matching pairs",
        verify:"Verifying matches",mapping:"Mapping cameras",refine:"Refining points",
        repair:"Merging sections",export:"Saving run"};
    return steps[stage] ? phase+" · "+steps[stage] : job.stage;
}
const imageURLs = (spec, key, source, i) =>
    (spec.frames[i][key] || []).map((_,lens) => [key,source,i,lens].join("/"));
const maskURLs = (spec, source) => spec.frames.map((_,i) => imageURLs(spec,"masks",source,i));

async function session() {
    const params = new URLSearchParams(location.search);
    let state = await request("state");
    const runs = () => state.jobs.filter(j => j.run);
    const revisions = () => state.jobs.filter(j => j.revision);
    const hasRun = id => runs().some(j => j.id === id) || id === 0 && state.initial;
    const hasSource = id => id === 0 || revisions().some(j => j.id === id);
    const latest = runs().at(-1)?.id ?? (state.initial ? 0 : -1);
    const wanted = Number(params.get("run") ?? state.startRun ?? latest);
    const runId = wanted === -1 || hasRun(wanted) ? wanted : latest;
    const draft = runId < 0;
    const prior = state.jobs.find(j => j.id === runId)?.settings;
    const savedSource = prior?.source ?? 0;
    const active = state.spatial && !params.has("run") ? state.selection : null;
    let source = Number(params.get("source") ?? active ?? (draft ? revisions().at(-1)?.id ?? 0 : savedSource));
    if (!hasSource(source)) source = savedSource;
    const preview = !draft && state.preview;
    const geometryPath = (preview ? "preview/" : "points/") + runId;
    get("loading").textContent = draft ? "Opening frames…" : "Opening reconstruction…";
    let [manifest,run,geometry] = await Promise.all([
        request("manifest/" + source), draft ? null : request("report/"+runId),
        draft ? null : binary(geometryPath)
    ]);
    const n = manifest.frames.length;
    if (draft) {
        run = {model:"rig", views:manifest.frames, points:[], pairs:[], sensors:manifest.sensors,
               width:manifest.width*manifest.sensors.length, height:manifest.height};
    }
    const previousRepair = !state.components && runs().reverse()
        .find(job => job.settings.kind === "repair" && job.settings.source === source);
    const gap = run.repair ? {
        first:run.repair.left_frames+1, last:run.repair.left_frames+run.repair.inserted_frames,
        overlap:run.repair.overlap_left
    } : previousRepair ? {
        first:previousRepair.settings.first, last:previousRepair.settings.last, overlap:previousRepair.settings.overlap
    } : state.gap;
    const frame = Number(params.get("frame"));
    const selected = Number.isInteger(frame) && frame > 0 && frame <= n ? frame-1 :
        run.repair || (state.components || previousRepair) && state.repair ? Math.floor((gap.first+gap.last)/2)-1 : 0;
    const photos = manifest.frames.map((_,i) =>
        draft || state.spatial ? imageURLs(manifest,"images",source,i) : ["photo/"+runId+"/"+i]);
    let review;
    const view = showRun({
        run, photos, masks:maskURLs(manifest,source), name:state.name,
        live:{draft, geometry, preview, selected, error, setGap, canRepair:state.repair, frames:manifest.frames,
              onSelection:() => review?.draw(), samples:i => binary("samples/"+runId+"/"+i),
              track:i => request("track/"+runId+"/"+i)}
    });
    const aside = document.querySelector("aside");
    const tabs = [...document.querySelectorAll("[data-panel]")];
    const running = () => state.jobs.at(-1)?.status === "running" ? state.jobs.at(-1) : null;
    const action = get("action");
    const isRepair = () => action.value === "repair";
    let pending = null;
    let refreshing = false;
    let timer;
    let sourceRequest = 0;
    function error(message = "") {
        get("notice").hidden = !message;
        get("notice").textContent = message;
        if (message) get("notice").scrollIntoView({block:"nearest"});
    }
    function panel(name) {
        aside.dataset.panel = name;
        for (const tab of tabs) pressed(tab, tab.dataset.panel === name);
        aside.scrollTop = 0;
        validate();
    }
    function openRun(id, tab = "inspect") {
        const url = new URL(location.href);
        url.search = new URLSearchParams({run:id, frame:view.selected+1, panel:tab});
        location.assign(url);
    }
    function sourceLabel(job) {
        const id = job.settings.source;
        if (!id) return "Original";
        const s = state.jobs.find(item => item.id === id)?.settings;
        return s?.mode ? s.mode.toUpperCase() + " #" + id : "Edited #" + id;
    }
    function populate() {
        const select = get("runs");
        select.replaceChildren();
        for (const job of runs().reverse()) {
            const name = job.settings.kind === "rig" && revisions().length ? "Full · "+sourceLabel(job) : jobName(job);
            select.add(new Option("#"+job.id+" · "+name,job.id));
        }
        if (state.initial) select.add(new Option(state.name,0));
        select.add(new Option("Source frames",-1));
        select.value = runId;
        select.title = state.name+" · "+select.selectedOptions[0].text;
        review?.list(select.options);
        const inputs = get("sources");
        inputs.replaceChildren(new Option("Original",0));
        for (const job of revisions()) inputs.add(new Option("#"+job.id+" · "+jobName(job),job.id));
        inputs.value = source;
        get("mask-revisions").hidden = inputs.options.length < 2;
        get("changed").hidden = draft || savedSource === source;
    }
    async function useSource(id, display = true) {
        const ticket = ++sourceRequest;
        const spec = await request("manifest/"+id);
        if (ticket !== sourceRequest) return;
        manifest = spec;
        source = id;
        populate();
        if (display) get("large-mask").checked = get("mask").checked = true;
        view.updateMasks(maskURLs(spec,id));
        const url = new URL(location.href);
        url.searchParams.set("source",id);
        url.searchParams.set("run",runId);
        url.searchParams.set("frame",view.selected+1);
        history.replaceState(null,"",url);
    }
    get("runs").onchange = e => openRun(Number(e.target.value));
    get("sources").onchange = e => useSource(Number(e.target.value)).catch(err => {
        populate();
        error(err.message);
    });

    // Probe on project open. A saved job can request a device absent on this host.
    if (state.devices) {
        const select = get("backend");
        const names = {cpu:"CPU", metal:"Metal", vulkan:"Vulkan"};
        for (const option of select.options) {
            if (option.value === "auto") {
                option.textContent = "Auto · " + names[state.devices.preferred];
            } else if (!state.devices[option.value]) {
                option.disabled = true;
                option.textContent += " · unavailable";
            }
        }
    }
    // Gap endpoints are inclusive and one-based throughout the UI and job API.
    function validate() {
        const first = get("first").valueAsNumber, last = get("last").valueAsNumber;
        const overlap = get("overlap").valueAsNumber;
        const repair = isRepair();
        get("settings").classList.toggle("full", !repair);
        for (const input of document.querySelectorAll(".gap input")) input.disabled = !repair;
        let message;
        if (repair) {
            if (![first,last,overlap].every(Number.isInteger) || overlap < 3 || overlap > 31) {
                message = "Use whole frame numbers and 3–31 frames of overlap.";
            } else if (first > last) {
                message = "The first frame must precede or equal the last.";
            } else if (first <= overlap || last+overlap > n) {
                message = "Leave at least "+overlap+" frames on each side of the gap.";
            } else if (last-first+1+2*overlap > 64) {
                message = "The gap and both overlaps must fit within 64 frames.";
            }
        }
        if (get("backend").selectedOptions[0]?.disabled) {
            message = "This device is unavailable. Choose Auto or another compute option.";
        }
        get("validation").hidden = !message;
        get("validation").textContent = message || "";
        get("start").disabled = !!message || !!running() || pending === "starting";
        get("start").querySelector("span").textContent = repair ? "Run repair" : "Reconstruct all";
        get("run-note").textContent = running() ? "Another job is running." :
            state.spatial ? "Saves a new solution in this project. Gap repair uses legacy runs." :
            n < 7 ? "A gap repair needs at least seven frames." :
            manifest.raw_tracks ? "Gap repair requires refined tracks." : "Saves a new run";
        if (repair && aside.dataset.panel === "repair" && !message) view.highlight(first,last);
        else view.highlight(1,-1);
    }
    function setGap(first, last) {
        if (!state.repair) return;
        action.value = "repair";
        get("first").value = first;
        get("last").value = last;
        panel("repair");
    }
    function configure(settings) {
        action.querySelector("[value=repair]").disabled = !state.repair;
        action.value = settings.kind === "repair" && state.repair ? "repair" : "rig";
        get("threads").max = state.maxThreads;
        for (const key of ["first","last","overlap","backend","window","threads","detector"]) {
            if (settings[key] !== undefined) get(key).value = settings[key];
        }
        get("reuse").checked = settings.reuse ?? true;
        validate();
    }
    configure({
        kind: prior?.kind || (draft && !state.components ? "rig" : "repair"),
        ...gap, threads:Math.min(state.maxThreads,8), backend:state.backend,
        window:state.window || run.pair_window || 5, ...prior
    });
    get("settings").oninput = validate;
    for (const id of ["first","last"]) get(id).onchange = () => {
        const i = get(id).valueAsNumber;
        if (Number.isInteger(i) && i > 0 && i <= n) view.select(i-1);
    };
    get("settings").onsubmit = e => {
        e.preventDefault();
        if (get("start").disabled) return;
        const settings = {kind:action.value, source, window:get("window").valueAsNumber,
            detector:get("detector").value, threads:get("threads").valueAsNumber, backend:get("backend").value};
        if (isRepair()) Object.assign(settings,{
            first:get("first").valueAsNumber, last:get("last").valueAsNumber,
            overlap:get("overlap").valueAsNumber, reuse:get("reuse").checked
        });
        start(settings).catch(err => error(err.message));
    };
    for (const tab of tabs) tab.onclick = () => panel(tab.dataset.panel);
    get("new-run").onclick = () => { action.value = "rig"; panel("repair"); };
    get("configure").onclick = () => {
        if (running()) {
            panel("jobs");
            return;
        }
        panel("repair");
        get("settings").scrollIntoView({block:"nearest"});
    };
    get("job-state").onclick = () => panel("jobs");

    connectBrush({
        width:run.width, height:run.height, modes:state.modes,
        frame:() => ({i:view.selected, source, masks:imageURLs(manifest,"masks",source,view.selected),
                      photos:imageURLs(manifest,"images",source,view.selected)}),
        save:async (i, revision, values) => {
            const result = await post("paint/"+revision+"/"+(i+1),values,true);
            state = await request("state");
            drawJobs();
            await useSource(result.id);
        },
        generate:start
    });
    async function start(settings) {
        pending = "starting";
        error();
        validate();
        try {
            const result = await post("jobs",settings);
            pending = result.id;
            panel("jobs");
            await update();
        } catch (err) {
            pending = null;
            validate();
            throw err;
        }
    }
    function jobCard(job) {
        const s = job.settings;
        const card = document.createElement("article");
        card.className = "job";
        card.id = "job-"+job.id;
        card.dataset.status = job.status;
        const title = add(card,"div",undefined,"line");
        add(title,"h3","#"+job.id+" · "+jobName(job));
        add(title,"span",job.status[0].toUpperCase()+job.status.slice(1),job.status);
        add(card,"p",undefined,"stage");
        if (job.status === "running") add(card,"div",undefined,"stages");
        if (s.kind === "rig" || s.kind === "repair") {
            const backend = job.backend || s.backend;
            const suffix = job.registered === undefined ? "" : " · "+job.registered+"/"+n+" frames";
            add(card,"p",backend.toUpperCase()+" · "+s.threads+" threads · Window "+s.window+suffix);
            add(card,"p","Input · "+sourceLabel(job)+" · Detector · "+s.detector);
            if (job.reused) {
                const r = job.reused;
                add(card,"p","Reused "+r.features+"/"+r.feature_total+" lens feature sets and "+
                    r.matches+"/"+r.match_total+" local matches");
            }
            if (s.kind === "repair") add(card,"p",undefined,"sides");
        }
        const actions = add(card,"div",undefined,"actions");
        const button = (text,fn) => {
            const b = add(actions,"button",text);
            b.onclick = () => Promise.resolve(fn()).catch(err => error(err.message));
            return b;
        };
        if (job.status === "running") {
            const stop = button("Cancel",async () => {
                stop.disabled = true;
                try {
                    await post("cancel",{id:job.id});
                } catch (err) {
                    if (stop.isConnected && running()?.id === job.id) stop.disabled = false;
                    throw err;
                }
                await update();
            });
        } else {
            if (job.run) button(job.id === runId ? "Inspect" : "Open run",() => job.id === runId ? panel("inspect") : openRun(job.id));
            if (job.revision) button("Use masks",async () => { await useSource(job.id); panel("repair"); });
            if (s.kind === "repair" || s.kind === "rig") {
                button("Load settings",async () => {
                    await useSource(s.source,false);
                    configure(s);
                    panel("repair");
                });
            }
        }
        const details = add(card,"details");
        add(details,"summary","Job log");
        add(details,"pre");
        details.open = job.status === "failed";
        return card;
    }
    function drawJobs() {
        const busy = running();
        updatePulseJob(busy);
        get("job-dot").hidden = get("job-state").hidden = !busy;
        get("edit-mask").disabled = !!busy;
        if (busy) get("job-state").textContent = describeStage(busy);
        if (draft) {
            get("status").textContent = busy ? "Running" : "Ready";
            get("empty").querySelector("h2").textContent = busy ? jobName(busy) : "Ready to reconstruct";
            get("empty").querySelector("p").textContent = busy ? describeStage(busy) :
                "Check the frames and masks, then start a run.";
            get("configure").textContent = busy ? "Show progress" : "Show run settings";
        }
        const list = get("job-list");
        if (!state.jobs.length) {
            list.textContent = "No jobs yet. New runs and mask revisions will appear here.";
            return;
        }
        if (!list.children.length) list.textContent = "";
        for (const job of state.jobs) {
            let card = get("job-"+job.id);
            if (!card) {
                card = jobCard(job);
                list.prepend(card);
            } else if (card.dataset.status !== job.status) {
                const next = jobCard(job);
                card.replaceWith(next);
                card = next;
            } else if (job.status !== "running") continue;
            const elapsed = Number.isFinite(job.elapsed) ? " · "+job.elapsed.toFixed(1)+" s" : "";
            card.querySelector(".stage").textContent = describeStage(job)+elapsed;
            const sides = card.querySelector(".sides");
            if (sides) sides.textContent = Object.entries(job.sides).map(([side,mode]) => side+" "+mode).join(" · ");
            const progress = card.querySelector(".stages");
            if (progress) {
                progress.replaceChildren();
                // Feature extraction and matching interleave. Show both
                // counters independently instead of inventing a wall-time %.
                for (const [key,[done,total]] of Object.entries(job.progress)) {
                    if (!["features","match","masking"].includes(key) || !total) continue;
                    const label = {features:"Frames",match:"Matched pairs",masking:"Masked frames"}[key];
                    stat(progress,label,number(done)+" / "+number(total));
                    const bar = add(progress,"progress");
                    bar.setAttribute("aria-label",label);
                    bar.max = total;
                    bar.value = done;
                }
                if (!progress.children.length || ["features","match","masking"].every(key => {
                    const [a,b] = job.progress[key] || [0,0];
                    return a >= b;
                })) {
                    add(progress,"progress").setAttribute("aria-label",job.stage);
                }
            }
            card.querySelector("details").hidden = !job.log.length;
            card.querySelector("pre").textContent = job.log.join("\n");
        }
    }
    async function update() {
        if (refreshing) return;
        clearTimeout(timer);
        refreshing = true;
        try {
            const previous = state.jobs.at(-1);
            state = await request("state");
            const latest = state.jobs.at(-1);
            if (previous?.id !== latest?.id || previous?.status !== latest?.status) {
                populate();
                validate();
            }
            drawJobs();
            const finished = state.jobs.find(j => j.id === pending && j.status !== "running");
            if (finished) {
                pending = null;
                validate();
                if (finished.revision) {
                    await useSource(finished.id);
                    if (aside.dataset.panel === "jobs") panel("repair");
                }
                if (finished.run && aside.dataset.panel === "jobs") openRun(finished.id);
            }
        } catch (err) {
            error("Could not refresh Studio. "+err.message);
        } finally {
            refreshing = false;
            if (running() || pending) timer = setTimeout(update,450);
            else if (!document.hidden) timer = setTimeout(update,12000);
        }
    }
    if (!draft) review = setupReview(view, runId, run, state.repair, setGap);
    populate();
    drawJobs();
    const initialPanel = params.get("panel");
    panel(["inspect","repair","jobs"].includes(initialPanel) ? initialPanel :
        running() ? "jobs" : draft || state.components ? "repair" : "inspect");
    document.body.classList.remove("loading");
    if (preview) {
        binary("points/"+runId).then(view.complete).catch(err => {
            error("Full cloud unavailable. Showing the preview only. " + err.message);
        });
    }
    timer = setTimeout(update,running() ? 450 : 12000);
    window.addEventListener("focus", update);
}
session().catch(error => {
    get("loading").textContent = "Studio could not open this project. " + error.message;
    get("loading").classList.add("warning");
    console.error(error);
});
