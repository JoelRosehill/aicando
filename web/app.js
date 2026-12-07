const $ = (id) => document.getElementById(id);
let lastJob = null;
let previewJob = null;

async function api(path, method = "GET", body = null) {
  const response = await fetch(path, {method, credentials: "same-origin", headers: body ? {"Content-Type": "application/json"} : {}, body: body ? JSON.stringify(body) : undefined});
  let data;
  try { data = await response.json(); } catch { data = {}; }
  if (!response.ok) throw new Error(data.detail || `Request failed (${response.status})`);
  return data;
}

function error(message) {
  const box = $("error");
  box.textContent = message;
  box.hidden = false;
  clearTimeout(error.timer);
  error.timer = setTimeout(() => { box.hidden = true; }, 6000);
}

function showPairing() {
  $("pair-panel").hidden = false;
  $("controller").hidden = true;
  $("connection").textContent = "Not paired";
  $("connection").classList.remove("online");
}

function answerCard(item) {
  const card = document.createElement("article");
  card.className = "answer";
  const kind = document.createElement("div");
  kind.className = "kind";
  kind.textContent = item.kind === "text" ? "Text answer" : item.kind === "multi" ? "Select all" : "Select one";
  card.append(kind);
  const question = document.createElement("h3");
  question.textContent = item.question || "Visible task";
  card.append(question);
  if (item.kind === "text") {
    const value = document.createElement("div");
    value.className = "value";
    value.textContent = item.text || "Answer needs more context";
    card.append(value);
    if (item.text) {
      const button = document.createElement("button");
      button.className = "type-button";
      button.textContent = "Type into focused field";
      button.addEventListener("click", async () => {
        try { await api("/api/type", "POST", {answer_id: item.id}); button.textContent = "Typing requested"; }
        catch (e) { error(e.message); }
      });
      card.append(button);
    }
  } else {
    const list = document.createElement("ul");
    for (const choice of item.choices || []) {
      const li = document.createElement("li");
      li.textContent = choice;
      list.append(li);
    }
    card.append(list);
    if (!item.choices?.length) {
      const missing = document.createElement("p");
      missing.textContent = "Answer needs more context";
      card.append(missing);
    }
  }
  if (item.note) {
    const note = document.createElement("p");
    note.className = "note";
    note.textContent = item.note;
    card.append(note);
  }
  return card;
}

function render(state) {
  $("pair-panel").hidden = true;
  $("controller").hidden = false;
  $("device-name").textContent = state.device;
  $("connection").textContent = state.connected ? "Connected" : "Computer offline";
  $("connection").classList.toggle("online", state.connected);
  $("status-pill").textContent = state.status === "done" ? "Done" : state.status === "error" ? "Needs attention" : state.status[0].toUpperCase() + state.status.slice(1);
  $("message").textContent = state.message || "Ready to capture.";
  $("capture").disabled = !state.connected || ["capturing", "reading", "filling"].includes(state.status);
  $("results").hidden = !state.answers.length;
  if (state.job_id !== lastJob || JSON.stringify(state.answers) !== render.answers) {
    $("answer-list").replaceChildren(...state.answers.map(answerCard));
    lastJob = state.job_id;
    render.answers = JSON.stringify(state.answers);
  }
  $("preview-toggle").hidden = !state.has_screenshot;
  if (state.job_id !== previewJob) {
    $("preview").hidden = true;
    $("preview").removeAttribute("src");
    previewJob = state.job_id;
  }
}

async function refresh() {
  try { render(await api("/api/state")); }
  catch (e) { if (e.message.includes("Pair")) showPairing(); else error(e.message); }
}

$("pair-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try { await api("/api/pair", "POST", {code: $("code").value.trim()}); $("code").value = ""; await refresh(); }
  catch (e) { error(e.message); }
});
$("capture").addEventListener("click", async () => {
  const mode = document.querySelector('input[name="mode"]:checked').value;
  try { await api("/api/capture", "POST", {mode}); await refresh(); }
  catch (e) { error(e.message); }
});
$("stop").addEventListener("click", async () => {
  try { await api("/api/stop", "POST"); await refresh(); }
  catch (e) { error(e.message); }
});
$("preview-toggle").addEventListener("click", () => {
  const img = $("preview");
  img.hidden = !img.hidden;
  if (!img.hidden) img.src = "/api/screenshot?t=" + Date.now();
});
$("logout").addEventListener("click", async () => {
  try { await api("/api/logout", "POST"); showPairing(); }
  catch (e) { error(e.message); }
});
refresh();
setInterval(refresh, 1300);
