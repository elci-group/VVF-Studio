"use strict";
const get = id => document.getElementById(id);
const form = get("filters"), results = get("results"), status = get("status");
const next = get("next"), previous = get("previous"), error = get("error");
const token = document.querySelector('meta[name="studio-session"]').content;
const audioNames = {sidecar:"PCM sidecar observed", absent:"No sidecar observed", suspect:"Suspicious sidecar"};
const pictureNames = {rgbv:"RGBV", vvf:"VVF", offline:"Offline", unsafe:"Unsafe path"};
let query = new URLSearchParams(), starts = [null], page = 0, nextAfter = null;
let generation = 0, pending = null, navigation = 0, activeCollectionId = null;

// Session-local view state only. The raw authentication token never enters storage.
const catalogueView = (() => {
    const stableId = /^[a-f0-9]{32}$/;
    const prefix = (async () => {
        try {
            const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(token));
            return "studio-catalogue-view:" + Array.from(new Uint8Array(digest),
                b => b.toString(16).padStart(2, "0")).join("") + ":";
        } catch {
            return null;
        }
    })();
    const available = element => !!element && element.isConnected && !element.disabled &&
        element.getClientRects().length > 0;
    return Object.freeze({
        async recalled(key) {
            const scope = await prefix;
            try {
                const value = scope && sessionStorage.getItem(scope + key);
                return value && stableId.test(value) ? value : null;
            } catch {
                return null;
            }
        },
        remember(key, value) {
            void prefix.then(scope => {
                if (!scope) return;
                try {
                    if (value && stableId.test(value)) sessionStorage.setItem(scope + key, value);
                    else sessionStorage.removeItem(scope + key);
                } catch {
                    // A blocked or full browser store does not affect the catalogue.
                }
            });
        },
        origin(element) {
            return document.activeElement === element ? element : null;
        },
        restoreFocus(origin, fallback) {
            if (!origin) return;
            const active = document.activeElement;
            if (active !== origin && active !== document.body && active !== document.documentElement &&
                    available(active)) return; // The operator moved focus on purpose.
            const target = available(origin) ? origin : fallback;
            if (available(target)) target.focus({preventScroll: target === origin});
        }
    });
})();
for (const link of document.querySelectorAll("[data-catalog-jump]")) {
    link.addEventListener("click", event => {
        const target = get(link.hash.slice(1));
        if (target) {
            event.preventDefault();
            target.focus();
            target.scrollIntoView({block:"start"});
        }
    });
}

function add(tag, text, parent, cssClass) {
    const item = document.createElement(tag);
    if (cssClass) item.className = cssClass;
    item.textContent = text;
    parent.append(item);
    return item;
}

function offerAssets(assets) {
    results.catalogPage = assets.map(({id, label}) => ({id, label}));
    results.dispatchEvent(new Event("assetpage"));
}

async function load(focus = null) {
    // Drop old choices as soon as page filters or the cursor change.
    offerAssets([]);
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
        offerAssets(data.assets);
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
            catalogueView.restoreFocus(focus, get("results-title"));
        }
    }
}

function search(reset = false, collectionId = null) {
    navigation++;
    activeCollectionId = collectionId;
    catalogueView.remember("saved-search", collectionId);
    query = new URLSearchParams();
    if (!reset) {
        for (const [k,v] of new FormData(form)) if (String(v).trim()) query.set(k, String(v).trim());
    }
    starts = [null];
    page = 0;
    load();
}
form.addEventListener("submit", event => {event.preventDefault(); search();});
form.addEventListener("input", () => {navigation++;});
form.addEventListener("reset", () => search(true));
previous.addEventListener("click", () => {
    if (page > 0) {
        navigation++;
        page--;
        load(catalogueView.origin(previous));
    }
});
next.addEventListener("click", () => {
    if (nextAfter !== null) {
        starts.length = page + 1;
        starts.push(nextAfter);
        navigation++;
        page++;
        load(catalogueView.origin(next));
    }
});
load();

const picker = get("collection-picker"), collectionName = get("collection-name");
const collectionStatus = get("collection-status"), collectionError = get("collection-error");
const collectionDialog = get("collection-confirm");
let collectionItems = [], collectionsBusy = true, collectionReady = false, removalId = null, removalFocus = null;

function collectionSelected() {
    return collectionItems.find(item => item.id === picker.value);
}

function collectionButtons() {
    const blocked = collectionsBusy || !collectionReady;
    const selected = !!collectionSelected();
    picker.disabled = blocked;
    collectionName.disabled = blocked;
    get("collection-save").disabled = blocked || !collectionName.value.trim();
    get("collection-open").disabled = blocked || !selected;
    get("collection-rename").disabled = blocked || !selected || !collectionName.value.trim();
    get("collection-remove").disabled = blocked || !selected;
}

function renderCollections(selection = "") {
    picker.replaceChildren(new Option("Choose a saved search", ""),
        ...collectionItems.map(item => new Option(item.name, item.id)));
    picker.value = selection;
}

async function collectionRequest(command = null) {
    const headers = {"X-Studio-Token": token};
    const options = {headers, credentials:"same-origin", cache:"no-store"};
    if (command) {
        headers["Content-Type"] = "application/json";
        Object.assign(options, {method:"POST", body:JSON.stringify(command)});
    }
    const response = await fetch("/asset-collections", options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "The saved search could not be updated.");
    return data;
}

async function loadCollections() {
    try {
        const data = await collectionRequest();
        collectionItems = data.collections;
        const remembered = await catalogueView.recalled("saved-search");
        collectionReady = true;
        if (!navigation && remembered && collectionItems.some(item => item.id === remembered)) {
            renderCollections(remembered);
            collectionName.value = collectionSelected().name;
            openCollection(true);
        } else {
            renderCollections();
            if (!navigation && remembered) catalogueView.remember("saved-search", null);
        }
    } catch (problem) {
        collectionError.textContent = problem.message;
    } finally {
        collectionsBusy = false;
        collectionButtons();
    }
}

async function submitCollection(command, focus = null) {
    if (collectionsBusy || !collectionReady) return;
    collectionsBusy = true;
    collectionButtons();
    collectionStatus.textContent = "";
    collectionError.textContent = "";
    try {
        const data = await collectionRequest(command);
        collectionItems = data.collections;
        renderCollections(command.op === "remove" ? "" : data.id);
        collectionName.value = collectionSelected()?.name || "";
        if (command.op === "remove" && activeCollectionId === command.id) {
            activeCollectionId = null;
            catalogueView.remember("saved-search", null);
        }
        collectionStatus.textContent = {save:"Saved search added.", rename:"Saved search renamed.",
            remove:"Saved search removed. Media unchanged."}[command.op];
    } catch (problem) {
        collectionError.textContent = problem.message;
    } finally {
        collectionsBusy = false;
        collectionButtons();
        catalogueView.restoreFocus(focus, picker);
    }
}

function currentFilters() {
    const filters = {};
    for (const [k,v] of new FormData(form)) {
        const cleaned = String(v).trim();
        if (cleaned) filters[k] = (k === "width" || k === "height") ? Number(cleaned) : cleaned;
    }
    return filters;
}

function openCollection(restored = false) {
    const selected = collectionSelected();
    if (!selected) return;
    for (const key of ["query", "representation", "audio", "width", "height"])
        form.elements.namedItem(key).value = selected.filters[key] ?? "";
    collectionError.textContent = "";
    collectionStatus.textContent = (restored ? "Restored " : "Opened ") + selected.name + ".";
    search(false, selected.id);
}

picker.addEventListener("change", () => {
    collectionName.value = collectionSelected()?.name || "";
    collectionButtons();
});
collectionName.addEventListener("input", collectionButtons);
get("collection-open").addEventListener("click", () => openCollection());
get("collection-save").addEventListener("click", event => {
    if (form.reportValidity()) submitCollection({op:"save", name:collectionName.value, filters:currentFilters()},
        catalogueView.origin(event.currentTarget));
});
get("collection-rename").addEventListener("click", event => {
    const selected = collectionSelected();
    if (selected) submitCollection({op:"rename", id:selected.id, name:collectionName.value},
        catalogueView.origin(event.currentTarget));
});
get("collection-remove").addEventListener("click", event => {
    const selected = collectionSelected();
    if (!selected) return;
    removalId = selected.id;
    removalFocus = catalogueView.origin(event.currentTarget);
    get("collection-remove-help").textContent = "Remove " + selected.name + "? The source media will stay in the project.";
    collectionDialog.returnValue = "";
    collectionDialog.showModal();
});
collectionDialog.addEventListener("close", () => {
    const id = removalId;
    const origin = removalFocus;
    removalId = removalFocus = null;
    if (collectionDialog.returnValue === "remove" && id) submitCollection({op:"remove", id}, origin);
    else catalogueView.restoreFocus(origin, picker);
});
loadCollections();
