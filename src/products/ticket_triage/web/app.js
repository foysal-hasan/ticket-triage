import { $, action, api as call, busy, el, say, showUser } from "/static/common.js";

const api = (path, ...rest) => call("/ticket-triage" + path, ...rest);
const POLL_MS = 1500, PAGE = 50, LEVELS = ["critical", "high", "normal", "low"];
const STATUS = { working: "Ranking", ready: "Ranked", failed: "Failed" };
let run = null, timer = 0, oldest = null, last = null;

// Runs
async function loadRuns(older = false) {
  const list = await api(`/runs?limit=${PAGE}` + (older && oldest ? `&before=${oldest}` : ""));
  oldest = list.at(-1)?.id ?? oldest;
  $("older").hidden = list.length < PAGE;
  if (!older) $("run-list").replaceChildren();
  $("run-list").append(...list.map((r) => el("tr", {}, el("td", {}, el("a", { href: `#run/${r.id}`, textContent: r.name })), el("td", { textContent: r.tickets }), el("td", { textContent: STATUS[r.status] }), el("td", { textContent: `${new Date(r.created_at).toLocaleString()}, ${r.created_by}` }))));
  if (!older && !list.length) $("run-list").append(el("tr", {}, el("td", { colSpan: 4, textContent: "No runs yet. Upload an export, or try the example tickets." })));
}
$("older").onclick = (e) => busy(e.target, "Loading…", () => loadRuns(true));
$("upload").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, "Uploading…", async () => { const added = await api("/runs/csv", "POST", new FormData(e.target)); e.target.reset(); location.hash = `#run/${added.id}`; });
};
$("example").onclick = (e) => busy(e.target, "Adding…", async () => { location.hash = `#run/${(await api("/runs/example", "POST")).id}`; });

// One run
async function openRun(id) {
  run = null; $("summary").replaceChildren(); $("queue").replaceChildren(); $("evaluation").replaceChildren(); $("queue-part").hidden = true; $("filter").value = "";
  await show(await api(`/runs/${id}`));
}
async function show(fresh) {
  const before = run;
  run = fresh; renderSummary(); follow();
  if (run.status === "ready" && before?.status !== "ready") { $("queue-part").hidden = false; await loadQueue(); }
  else if (before && before.ai_read !== run.ai_read) $("reorder").hidden = false; // Reloading now would undo what somebody is choosing.
}
const waiting = (r) => r.status === "working" || r.ai_status === "working";
// Ranking and the AI run in the background, so look again until they are done.
function follow() {
  clearTimeout(timer);
  if (!run || !waiting(run)) return;
  const id = run.id;
  timer = setTimeout(async () => {
    try { const fresh = await api(`/runs/${id}`); if (run?.id === id) await show(fresh); }
    catch (e) { if (run?.id === id) { say(e.message, true); follow(); } }
  }, POLL_MS);
}
function renderSummary() {
  const r = run, parts = [el("h1", { textContent: r.name }), el("small", { textContent: `${r.tickets} tickets, added ${new Date(r.created_at).toLocaleString()} by ${r.created_by}` })];
  if (r.status === "working") parts.push(el("p", { className: "note", textContent: "Ranking the tickets. This takes a few seconds." }));
  if (r.status === "failed") parts.push(el("p", { className: "note", textContent: r.error }));
  if (r.status === "ready") parts.push(el("ul", { className: "counts" }, ...LEVELS.map((u) => el("li", { className: u }, el("b", { textContent: r.by_urgency[u] ?? 0 }), u)), el("li", {}, el("b", { textContent: r.unsure }), "not sure, needs a person")));
  if (r.ai_status === "working") parts.push(el("p", { className: "note", textContent: `The AI has read ${r.ai_read} of ${r.tickets} tickets. The queue below already works.` }));
  if (r.ai_error) parts.push(el("p", { className: "note", textContent: `The AI read ${r.ai_read} of ${r.tickets} tickets, then stopped: ${r.ai_error} The other tickets keep the ranking of the rules.` }));
  if (r.ai_status === "ready") parts.push(el("p", { className: "soft", textContent: "The AI has read every ticket. Its labels were checked against the text." }));
  const ai = r.status === "ready" && ["none", "failed"].includes(r.ai_status) && action(r.ai_status === "none" ? "Read with AI too" : "Go on with AI", (e) => busy(e.target, "Starting…", async () => show(await api(`/runs/${r.id}/ai`, "POST"))));
  const remove = action("Delete run", (e) => { if (confirm(`Delete “${r.name}” and its tickets?`)) busy(e.target, "Deleting…", async () => { await api(`/runs/${r.id}`, "DELETE"); location.hash = "#runs"; }); });
  parts.push(el("div", { className: "row" }, ai, r.status === "ready" && el("a", { href: `/api/v1/ticket-triage/runs/${r.id}/queue.csv`, textContent: "Download queue as CSV" }), remove));
  if (ai) parts.push(el("small", { textContent: "The rules read phrases only. The AI may catch what they miss. This sends the tickets to Anthropic." }));
  $("summary").replaceChildren(...parts);
}

// Queue
async function loadQueue(more = false) {
  const id = run.id, filter = $("filter").value, query = new URLSearchParams(filter);
  query.set("limit", PAGE);
  if (more && last) { query.set("after", last.ticket_id); query.set("after_priority", last.priority); }
  const list = await api(`/runs/${id}/tickets?${query}`);
  if (run?.id !== id || $("filter").value !== filter) return;
  last = list.at(-1) ?? last;
  $("more").hidden = list.length < PAGE;
  if (!more) { $("queue").replaceChildren(); $("reorder").hidden = true; }
  $("queue").append(...list.map(ticketItem));
  if (!more && !list.length) $("queue").append(el("li", { textContent: "No tickets here." }));
}
function ticketItem(t) {
  const text = el("p", { className: "customer", textContent: t.body ?? t.excerpt + (t.excerpt.length === 300 ? "…" : "") });
  const select = el("select", { ariaLabel: `Urgency of ${t.id}` }, ...LEVELS.map((u) => el("option", { value: u, textContent: u, selected: u === t.urgency })));
  const item = el("li", { className: t.urgency }, el("span", { className: "level", textContent: t.urgency }), " ", el("small", { textContent: `${t.id}, ${t.category.replaceAll("_", " ")}, ${t.sentiment}` }), t.unsure && el("span", { className: "unsure", textContent: " Not sure" }),
    el("h3", { textContent: t.subject || "(no subject)" }), text, ...t.notes.map((textContent) => el("p", { className: "soft", textContent })), t.evidence.length > 0 && el("p", { className: "soft", textContent: `Why: ${t.evidence.join(", ")}` }), t.decided_by && el("p", { className: "soft", textContent: `Decided by ${t.decided_by}` }));
  const swap = (fresh) => { const next = ticketItem(fresh); item.replaceWith(next); next.querySelector("select").focus(); };
  const save = action(t.unsure ? "Confirm urgency" : "Save urgency", (e) => busy(e.target, "Saving…", async () => {
    const id = run.id, one = `/runs/${id}/tickets/${t.ticket_id}`;
    try { swap(await api(`${one}/urgency`, "PUT", { urgency: select.value, seen: t.urgency })); }
    catch (e) { swap(await api(one)); throw e; }
    const fresh = await api(`/runs/${id}`);
    if (run?.id === id) { run = fresh; renderSummary(); }
    $("reorder").hidden = false;
    return "Saved. The ticket keeps its place until you show the new order.";
  }));
  const whole = t.body === undefined && t.excerpt.length === 300 && action("Read all", (e) => busy(e.target, "Loading…", async () => swap(await api(`/runs/${run.id}/tickets/${t.ticket_id}`))));
  item.append(el("div", { className: "row" }, select, save, whole || ""));
  return item;
}
$("filter").onchange = () => loadQueue().catch((e) => say(e.message, true));
$("reorder").onclick = (e) => busy(e.target, "Loading…", () => loadQueue());
$("more").onclick = (e) => busy(e.target, "Loading…", () => loadQueue(true));

// Evaluation
const percent = (v) => (v === null ? "none" : `${v < 1 ? Math.min(99, Math.round(v * 100)) : 100}%`);
$("evaluate").onclick = (e) => busy(e.target, "Measuring…", async () => {
  const result = await api(`/runs/${run.id}/evaluation`), parts = [];
  if (result.urgency) parts.push(el("p", { textContent: `${result.buried_count} urgent ticket(s) were ranked too low. ${result.false_alarms} ticket(s) were ranked urgent but were not.` }), result.buried.length > 0 && el("ul", {}, ...result.buried.map((b) => el("li", { textContent: `${b.key}: labelled ${b.label}, ranked ${b.urgency}. ${b.subject}` }))));
  for (const field of ["urgency", "category", "sentiment"]) {
    const s = result[field];
    if (s) parts.push(el("h3", { textContent: `${field}: ${percent(s.accuracy)} right on ${s.n} labelled tickets` }), el("div", { className: "scroll" }, el("table", {}, el("thead", {}, el("tr", {}, ...["Label", "Right when used", "Found", "Tickets"].map((textContent) => el("th", { scope: "col", textContent })))), el("tbody", {}, ...Object.entries(s.classes).map(([name, c]) => el("tr", {}, ...[name, percent(c.precision), percent(c.recall), c.support].map((textContent) => el("td", { textContent }))))))));
  }
  if (result.unknown_labels.length) parts.push(el("p", { className: "note", textContent: `These labels cannot be compared: ${result.unknown_labels.join(", ")}. Use low, normal, high, critical; negative, neutral, positive; or billing, account, bug, shipping, feature_request, how_to, other.` }));
  $("evaluation").replaceChildren(...parts.filter(Boolean));
});

async function route() {
  const [name, id] = location.hash.slice(1).split("/"), view = name === "run" && id ? "run" : "runs";
  clearTimeout(timer); run = null;
  $("runs-view").hidden = view !== "runs"; $("run-view").hidden = view !== "run";
  document.querySelector("nav a").toggleAttribute("aria-current", view === "runs");
  say("Loading…");
  try { await (view === "run" ? openRun(id) : loadRuns()); say(""); } catch (e) { say(e.message, true); }
}
addEventListener("hashchange", route);
showUser().then(route, (e) => say(e.message, true));
