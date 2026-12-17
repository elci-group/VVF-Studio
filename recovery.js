"use strict";
const get = id => document.getElementById(id);
const token = document.querySelector('meta[name="studio-session"]').content;
const select = get("revision"), confirm = get("confirm"), restore = get("restore");
const feedback = get("feedback"), error = get("error"), result = get("result");
let pending = false;
function update() {
    select.disabled = pending || !select.value;
    confirm.disabled = pending || !select.value;
    restore.disabled = pending || !select.value || !confirm.checked;
    get("refresh").disabled = pending;
}
async function request(path, data) {
    const headers = {"X-Studio-Token": token};
    const options = {headers, credentials: "same-origin", cache: "no-store"};
    if (data) {
        headers["Content-Type"] = "application/json";
        Object.assign(options, {method: "POST", body: JSON.stringify(data)});
    }
    const response = await fetch(path, options);
    const receipt = await response.json();
    if (!response.ok) throw new Error(receipt.error || "The recovery request failed.");
    return receipt;
}
async function refresh() {
    pending = true;
    update();
    error.textContent = "";
    try {
        const data = await request("/recovery-list");
        get("source-name").textContent = "Original: " + data.project;
        select.replaceChildren(...data.checkpoints.map(item => new Option("Revision " + item.revision, item.revision)));
        if (!select.options.length) {
            select.add(new Option("No automatic checkpoints available", ""));
            feedback.textContent = "If you made a manual checkpoint, use the Studio recover command.";
        } else feedback.textContent = data.checkpoints.length + " checkpoint(s) available.";
        confirm.checked = false;
    } catch (e) {
        error.textContent = e.message;
    } finally {
        pending = false;
        update();
    }
}
async function recover() {
    if (restore.disabled) return;
    pending = true;
    update();
    result.hidden = true;
    error.textContent = "";
    feedback.textContent = "Verifying and copying media. Leave this page open.";
    try {
        const data = await request("/recovery-restore", {revision: Number(select.value)});
        get("result-project").textContent = data.project + " · revision " + data.revision + " · " + data.assets + " asset(s)";
        result.hidden = false;
        feedback.textContent = "Recovery completed. The original was not changed.";
        confirm.checked = false;
    } catch (e) {
        error.textContent = e.message;
        feedback.textContent = "";
    } finally {
        pending = false;
        update();
    }
}
select.addEventListener("change", () => { confirm.checked = false; update(); });
confirm.addEventListener("change", update);
get("refresh").addEventListener("click", refresh);
restore.addEventListener("click", recover);
refresh();
