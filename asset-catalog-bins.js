"use strict";

(() => {
    const byId = id => document.getElementById(id);
    const panel = byId("manual-bins");
    const results = byId("results"), members = byId("bin-members");
    const picker = byId("bin-picker"), sourcePicker = byId("bin-source"), name = byId("bin-name");
    const status = byId("bin-status"), error = byId("bin-error"), memberStatus = byId("bin-member-status");
    const previous = byId("bin-prev"), next = byId("bin-next"), dialog = byId("bin-remove-confirm");
    const auth = document.querySelector('meta[name="studio-session"]').content;
    const availability = {present:"Picture path present", offline:"Offline picture", orphan:"Not registered"};
    let ready = false, busy = false, loadingMembers = false, generation = 0;
    let bins = [], page = 0, cursors = [null], nextAfter = null, removing = null, removalFocus = null;

    function bin() {
        return bins.find(item => item.id === picker.value);
    }

    function asset() {
        return (results.catalogPage || []).find(item => item.id === sourcePicker.value);
    }

    function update() {
        const idle = ready && !busy;
        picker.disabled = !idle;
        name.disabled = !idle;
        sourcePicker.disabled = !idle || !bin() || !(results.catalogPage || []).length;
        byId("bin-create").disabled = !idle || !name.value.trim();
        byId("bin-add").disabled = !idle || !bin() || !asset();
        byId("bin-refresh").disabled = busy;
        previous.disabled = !idle || loadingMembers || !bin() || page === 0;
        next.disabled = !idle || loadingMembers || !bin() || nextAfter === null;
        for (const button of members.querySelectorAll("button")) button.disabled = !idle || loadingMembers;
    }

    function sources() {
        const options = (results.catalogPage || []).map(x => new Option(x.label + " · " + x.id.slice(0,8), x.id));
        sourcePicker.replaceChildren(new Option("Choose an asset from this page", ""), ...options);
        update();
    }

    function renderBins(id) {
        picker.replaceChildren(new Option("Choose a manual bin", ""),
            ...bins.map(x => new Option(x.name + " · " + x.count, x.id)));
        if (bins.some(x => x.id === id)) picker.value = id;
        update();
    }

    async function request(path, payload) {
        const headers = {"X-Studio-Token":auth};
        const options = {headers, credentials:"same-origin", cache:"no-store"};
        if (payload) {
            headers["Content-Type"] = "application/json";
            Object.assign(options, {method:"POST", body:JSON.stringify(payload)});
        }
        const response = await fetch(path, options);
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "The manual bin request failed.");
        return data;
    }

    function memberRow(member, selected) {
        const row = document.createElement("li"), title = document.createElement("strong");
        title.textContent = member.label || "Missing catalogue entry";
        const detail = document.createElement("p");
        detail.textContent = availability[member.status] || "Unknown media state";
        const identity = document.createElement("code");
        identity.className = "asset-id";
        identity.textContent = member.asset_id;
        const remove = document.createElement("button");
        remove.type = "button";
        remove.textContent = "Remove from bin";
        remove.setAttribute("aria-label", "Remove " + title.textContent + " from bin · " + member.asset_id.slice(0,8));
        remove.addEventListener("click", () => {
            removing = {op:"remove", id:selected.id, asset_id:member.asset_id};
            removalFocus = catalogueView.origin(remove);
            byId("bin-confirm-description").textContent =
                "Remove " + title.textContent + " from " + selected.name + "? The source is not deleted.";
            dialog.returnValue = "";
            dialog.showModal();
        });
        row.append(title, detail, identity, remove);
        return row;
    }

    async function loadMembers(reset = false, focus = null) {
        if (reset) {
            page = 0;
            cursors = [null];
        }
        const selected = bin();
        const current = ++generation;
        nextAfter = null;
        error.textContent = "";
        members.replaceChildren();
        loadingMembers = !!selected;
        members.setAttribute("aria-busy", String(loadingMembers));
        memberStatus.textContent = selected ? "Loading bin members…" : "Choose a bin to see its assets.";
        update();
        if (!selected) return;

        try {
            const params = new URLSearchParams({id:selected.id, limit:"25"});
            if (cursors[page] !== null) params.set("after", cursors[page]);
            const data = await request("/asset-bin-members?" + params);
            if (current !== generation || selected.id !== picker.value) return;
            members.replaceChildren(...data.members.map(item => memberRow(item, selected)));
            nextAfter = data.next_after;
            memberStatus.textContent = data.members.length ?
                `Page ${page + 1} · ${data.members.length} member(s)` : "This bin has no assets.";
        } catch (problem) {
            if (current === generation) {
                memberStatus.textContent = "";
                error.textContent = problem.message;
            }
        } finally {
            if (current === generation) {
                loadingMembers = false;
                members.setAttribute("aria-busy", "false");
                update();
                catalogueView.restoreFocus(focus, byId("bin-members-title"));
            }
        }
    }

    async function list(focus = null) {
        if (busy) return;
        busy = true;
        update();
        error.textContent = "";
        try {
            const data = await request("/asset-bins");
            bins = data.bins;
            const selected = ready ? picker.value : await catalogueView.recalled("manual-bin");
            ready = true;
            renderBins(selected);
            if (selected && !picker.value) catalogueView.remember("manual-bin", null);
            await loadMembers(true);
        } catch (problem) {
            error.textContent = problem.message;
        } finally {
            busy = false;
            update();
            catalogueView.restoreFocus(focus, picker);
        }
    }

    async function change(payload, focus = null) {
        if (!ready || busy) return;
        busy = true;
        status.textContent = payload.op === "add" ? "Verifying the selected source…" : "";
        error.textContent = "";
        update();
        try {
            const data = await request("/asset-bins", payload);
            bins = data.bins;
            renderBins(data.id);
            catalogueView.remember("manual-bin", data.id);
            await loadMembers(true);
            if (payload.op === "create") {
                name.value = "";
                status.textContent = "Manual bin created.";
            } else if (payload.op === "add") {
                sourcePicker.value = "";
                status.textContent = data.changed ? "Verified asset added." : "That asset is already in this bin.";
            } else {
                status.textContent = data.changed ? "Reference removed. Source unchanged." : "The reference was already gone.";
            }
        } catch (problem) {
            status.textContent = "";
            error.textContent = problem.message;
        } finally {
            busy = false;
            update();
            const fallback = payload.op === "remove" ? byId("bin-members-title") :
                (sourcePicker.disabled ? picker : sourcePicker);
            catalogueView.restoreFocus(focus, fallback);
        }
    }

    panel.addEventListener("toggle", () => {
        if (panel.open && !ready) list();
    });
    if (panel.open) list();
    results.addEventListener("assetpage", sources);
    sources();
    picker.addEventListener("change", () => {
        catalogueView.remember("manual-bin", picker.value);
        sourcePicker.value = "";
        status.textContent = "";
        error.textContent = "";
        loadMembers(true);
    });
    name.addEventListener("input", update);
    byId("bin-refresh").addEventListener("click", event => list(catalogueView.origin(event.currentTarget)));
    byId("bin-create").addEventListener("click", event => change({op:"create", name:name.value},
        catalogueView.origin(event.currentTarget)));
    byId("bin-add").addEventListener("click", event => {
        const selected = bin(), candidate = asset();
        if (selected && candidate) change({op:"add", id:selected.id, asset_id:candidate.id},
            catalogueView.origin(event.currentTarget));
    });
    sourcePicker.addEventListener("change", update);
    previous.addEventListener("click", () => {if (page > 0) {page--; loadMembers(false, catalogueView.origin(previous));}});
    next.addEventListener("click", () => {
        if (nextAfter !== null) {
            cursors.length = page + 1;
            cursors.push(nextAfter);
            page++;
            loadMembers(false, catalogueView.origin(next));
        }
    });
    dialog.addEventListener("close", () => {
        const confirmed = removing, origin = removalFocus;
        removing = removalFocus = null;
        if (confirmed && dialog.returnValue === "remove") change(confirmed, origin);
        else catalogueView.restoreFocus(origin, byId("bin-members-title"));
    });
})();
