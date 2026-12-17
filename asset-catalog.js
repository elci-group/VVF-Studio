"use strict";
const get = id => document.getElementById(id);
const form = get("filters"), results = get("results"), status = get("status");
const next = get("next"), previous = get("previous"), error = get("error");
const token = document.querySelector('meta[name="studio-session"]').content;
const audioNames = {sidecar:"PCM sidecar observed", absent:"No sidecar observed", suspect:"Suspicious sidecar"};
const pictureNames = {rgbv:"RGBV", vvf:"VVF", offline:"Offline", unsafe:"Unsafe path"};
let query = new URLSearchParams(), starts = [null], page = 0, nextAfter = null;
let generation = 0, pending = null;

function add(tag, text, parent, cssClass) {
    const item = document.createElement(tag);
    if (cssClass) item.className = cssClass;
    item.textContent = text;
    parent.append(item);
    return item;
}

async function load() {
    const request = ++generation;
    pending?.abort();
    pending = new AbortController();
    previous.disabled = next.disabled = true;
    nextAfter = null;
    status.textContent = "Searching…";
    error.textContent = "";
    results.setAttribute("aria-busy", "true");
    const params = new URLSearchParams(query);
    params.set("limit", "25");
    if (starts[page] !== null) params.set("after", starts[page]);
    try {
        const response = await fetch("/asset-search?" + params, {
            credentials:"same-origin", cache:"no-store", signal:pending.signal,
            headers:{"X-Studio-Token":token}
        });
        const data = await response.json();
        if (request !== generation) return;
        if (!response.ok) throw new Error(data.error || "Search failed.");
        results.replaceChildren();
        get("source-name").textContent = "Project: " + data.project;
        for (const asset of data.assets) {
            const row = add("li", "", results);
            const v = asset.video;
            add("h3", asset.label, row);
            add("p", `${v.width} × ${v.height} · ${v.count} frame(s) · ${pictureNames[asset.representation]}`, row);
            add("p", audioNames[asset.audio_observation], row);
            add("code", asset.id, row, "asset-id");
        }
        nextAfter = data.next_after;
        status.textContent = data.assets.length
            ? `Page ${page + 1} · ${data.assets.length} result(s)` : "No matching assets.";
    } catch (problem) {
        if (request !== generation) return;
        results.replaceChildren();
        status.textContent = "";
        error.textContent = problem.message;
    } finally {
        if (request === generation) {
            results.setAttribute("aria-busy", "false");
            previous.disabled = page === 0;
            next.disabled = nextAfter === null;
        }
    }
}

function search() {
    query = new URLSearchParams();
    for (const [k,v] of new FormData(form)) if (String(v).trim()) query.set(k, String(v).trim());
    starts = [null];
    page = 0;
    load();
}
form.addEventListener("submit", event => {event.preventDefault(); search();});
form.addEventListener("reset", () => queueMicrotask(search));
previous.addEventListener("click", () => {if (page > 0) {page--; load();}});
next.addEventListener("click", () => {
    if (nextAfter !== null) {
        starts.length = page + 1;
        starts.push(nextAfter);
        page++;
        load();
    }
});
load();
