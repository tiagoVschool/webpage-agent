// Side panel: the only place the user approves anything. All host/page text is rendered with textContent.
import { startDecision, originOf } from "./lib/run_state.js";

const SOMETHING_ELSE = "Something else";
const RECONNECTING = "The extension is reconnecting — try Start again in a moment.";
const STOPPING = "Stopping — finishing the current step…";

// ---- pure helpers (tested in Node) -----------------------------------------

// The Usage box's three lines. A missing number shows as a dash, an unknown limit as nothing.
export function formatUsage(run, total, limit) {
  const known = (n) => n !== undefined && n !== null && n !== "" && Number.isFinite(Number(n));
  const d = (n) => (known(n) ? "$" + Number(n).toFixed(2) : "—");
  return { run: d(run), total: d(total), limit: known(limit) ? `Limit: ${d(limit)} in total` : "" };
}

// How a run ended, from the "finished" message's status: the status line and the result card's label.
export function endView(status) {
  if (status === "finished") return { state: "done", text: "Done", label: "Finished" };
  if (status === "aborted" || status === "stopped") return { state: "ready", text: "Stopped", label: "Stopped" };
  return { state: "fail", text: "Didn't finish", label: "Didn't finish" };
}

// The status line under the title. `ended` is endView() of the last run in this panel, or null.
export function statusLine({ active, stopping, waiting, ended }) {
  if (active && stopping) return { state: "work", text: "Stopping…" };
  if (active) return waiting ? { state: "wait", text: "Waiting for you" } : { state: "work", text: "Working" };
  return ended ? { state: ended.state, text: ended.text } : { state: "ready", text: "Ready" };
}

// The site shown after the status: the host of a web address or origin, nothing for other pages.
export function siteLabel(url) {
  try {
    const u = new URL(url);
    return u.protocol === "https:" || u.protocol === "http:" ? u.hostname : "";
  } catch { return ""; }
}

export function askChoices(options) {
  return [...(Array.isArray(options) ? options : []), SOMETHING_ELSE];
}

export const deniedMessage = (origin) => `Webpage Agent can't run on ${origin} without your permission.`;

const requestOrigin = async (chrome, origin) => {
  try { return (await chrome.permissions.request({ origins: [origin + "/*"] })) === true; } catch { return false; }
};

// Must be called straight from the click handler: permissions.request is the first thing it does.
export function startFlow({ chrome, tab, goal, post, say }) {
  const decision = startDecision(tab && tab.url);
  if (!decision.ok) { say(decision.message); return Promise.resolve(false); }
  if (!String(goal || "").trim()) { say("Type what you want the agent to do first."); return Promise.resolve(false); }
  const origin = originOf(tab.url);
  return requestOrigin(chrome, origin).then((granted) => {
    if (!granted) { say(deniedMessage(origin)); return false; }
    return post({ type: "start", goal: String(goal).trim(), tabId: tab.id, url: tab.url }) !== false;
  });
}

// Guards against double submits: busy is set synchronously, and released only if the start did not happen.
// With no connection to the worker nothing starts (checked again after Chrome's permission prompt).
export function createStarter({ chrome, getTab, getGoal, post, say, onBusy, isConnected = () => true }) {
  let starting = false;
  const postIfConnected = (m) => {
    if (!isConnected()) { say(RECONNECTING); return false; }
    post(m);
    return true;
  };
  return function start() {
    if (starting) return Promise.resolve(false);
    if (!isConnected()) { say(RECONNECTING); return Promise.resolve(false); }
    starting = true;
    onBusy(true);
    const release = () => { starting = false; onBusy(false); };
    return startFlow({ chrome, tab: getTab(), goal: getGoal(), post: postIfConnected, say }).then(
      (ok) => { if (ok) starting = false; else release(); return ok; },
      () => { release(); say("Could not start the agent."); return false; },
    );
  };
}

export function stopRun({ post, clearPrompt, say }) {
  clearPrompt();
  say(STOPPING);
  post({ type: "stop" });
}

export function permissionFlow({ chrome, origin, post }) {
  return requestOrigin(chrome, origin).then((granted) => {
    post({ type: "permission_result", origin, granted });
    return granted;
  });
}

// ---- DOM wiring ------------------------------------------------------------

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

function init() {
  const $ = (id) => document.getElementById(id);
  const goal = $("goal"), goalText = $("goal-text"), startBtn = $("start"), stopBtn = $("stop"), notice = $("notice");
  const promptBox = $("prompt"), log = $("log"), summary = $("summary"), result = $("result"), resultLabel = $("result-label");
  const statusEl = $("status"), statusText = $("status-text"), siteEl = $("site"), hint = $("hint"), activity = $("activity");
  const menuBtn = $("menu"), usage = $("usage"), costRun = $("cost-run"), costTotal = $("cost-total"), costLimit = $("cost-limit");
  let port = null;
  let active = false;
  let stopping = false;
  let waiting = false; // a prompt is on show and not answered yet
  let ended = null; // endView() of the last run in this panel
  let tab = null;
  let runSite = ""; // where the agent is during a run (the worker says when it moves)
  let lastLimit;

  const post = (m) => { try { port?.postMessage(m); } catch { /* port closed */ } };
  const say = (t) => { notice.textContent = t; };

  function renderStatus() {
    const v = statusLine({ active, stopping, waiting, ended });
    statusEl.className = "status " + v.state;
    statusText.textContent = v.text;
    const site = siteLabel(active ? runSite : tab?.url);
    siteEl.textContent = site ? "· " + site : "";
    log.className = active && !stopping && !waiting ? "working" : ""; // the latest update gets a spinner
  }

  function setActive(on) {
    active = on;
    if (!on) { stopping = false; waiting = false; }
    startBtn.disabled = on;
    startBtn.hidden = on;
    goal.disabled = on;
    goal.hidden = on;
    goalText.textContent = goal.value.trim();
    goalText.hidden = !on;
    stopBtn.disabled = !on || stopping;
    stopBtn.hidden = !on;
    stopBtn.textContent = stopping ? "Stopping…" : "Stop";
    renderStatus();
  }

  function showUsage(run, total) {
    const u = formatUsage(run, total, lastLimit);
    costRun.textContent = u.run;
    costTotal.textContent = u.total;
    costLimit.textContent = u.limit;
  }

  const setMenu = (open) => {
    usage.hidden = !open;
    menuBtn.setAttribute("aria-expanded", String(open));
  };

  const toLatest = () => { log.scrollTop = log.scrollHeight; }; // the list scrolls on its own; show its end
  const addLog = (t, cls) => {
    log.appendChild(el("li", t, cls));
    toLatest();
  };
  let pending = null; // the prompt on show: {origin, controls}; origin only for a permission prompt
  const clearPrompt = () => {
    pending?.controls.forEach((c) => { c.disabled = true; });
    pending = null;
    promptBox.replaceChildren();
    if (waiting) { waiting = false; renderStatus(); }
  };

  // Shows one pending block; after any answer its controls are disabled so a double click sends one answer.
  // The answer is kept in the log, so the run's record shows what the user decided after the prompt is gone.
  function showPrompt(kind, text, build, origin) {
    clearPrompt();
    promptBox.append(el("div", kind, "label"), el("p", text));
    const controls = [];
    const mine = { origin, controls };
    pending = mine;
    const record = (choice) => addLog(`${text} ${choice}`, "answer");
    // Locks the prompt on its first answer; false for any later one. Logs `choice` when given.
    // The card goes once answered; `pending` stays until the next prompt, so a late outcome can still be told.
    const answered = (choice) => {
      if (controls.some((c) => c.disabled)) return false;
      controls.forEach((c) => { c.disabled = true; });
      if (choice) record(choice);
      if (pending === mine) { promptBox.hidden = true; waiting = false; renderStatus(); }
      return true;
    };
    const send = (msg, choice) => { if (answered(choice)) post(msg); };
    build(promptBox, controls, { send, answered, record, current: () => pending === mine });
    promptBox.hidden = false;
    waiting = true;
    renderStatus();
    toLatest(); // the card took room from the list
    promptBox.scrollIntoView?.({ block: "end" });
  }
  const button = (label, controls, onClick, cls) => {
    const b = el("button", label, cls);
    b.type = "button";
    b.addEventListener("click", onClick);
    controls.push(b);
    return b;
  };

  function showAsk(m) {
    showPrompt("Question", m.question, (box, controls, { send }) => {
      const row = el("div", undefined, "buttons");
      const text = el("input");
      text.type = "text";
      text.placeholder = "Type your answer and press Enter";
      text.hidden = true;
      controls.push(text);
      askChoices(m.options).forEach((label, i) => {
        if (label === SOMETHING_ELSE) {
          row.appendChild(button(label, controls, () => { text.hidden = false; text.focus(); }));
        } else {
          row.appendChild(button(label, controls, () => send({ type: "answer", id: m.id, text: label }, `You answered "${label}".`),
            i === 0 ? "primary" : undefined)); // the agent's first suggestion stands out
        }
      });
      text.addEventListener("keydown", (e) => {
        const typed = text.value.trim();
        if (e.key === "Enter" && typed) send({ type: "answer", id: m.id, text: typed }, `You answered "${typed}".`);
      });
      box.append(row, text);
    });
  }

  function showConfirm(m) {
    showPrompt("Allow this?", m.message, (box, controls, { send }) => {
      const row = el("div", undefined, "buttons");
      row.append(
        button("Allow", controls, () => send({ type: "confirm_result", id: m.id, allowed: true }, "You chose Allow.")),
        button("Deny", controls, () => send({ type: "confirm_result", id: m.id, allowed: false }, "You chose Deny.")),
      );
      box.appendChild(row);
    });
  }

  function showWait(m) {
    showPrompt("Your turn", m.instructions, (box, controls, { send }) => {
      const row = el("div", undefined, "buttons");
      row.appendChild(button("I'm done", controls, () => send({ type: "user_done", id: m.id }, 'You clicked "I\'m done".'), "primary"));
      box.appendChild(row);
    });
  }

  function showPermission(m) {
    showPrompt("New site", `The agent wants to continue on ${m.origin} — Allow?`, (box, controls, { answered, record, current }) => {
      const row = el("div", undefined, "buttons");
      const decide = (allow) => {
        if (!answered(allow ? null : "You chose Deny.")) return;
        if (!allow) return post({ type: "permission_result", origin: m.origin, granted: false });
        // permissions.request runs inside this click handler, so the user gesture is intact. The log says
        // what came of it: Chrome's own dialog can still be declined, or the agent may have stopped waiting.
        permissionFlow({ chrome, origin: m.origin, post }).then((granted) => record(
          !current() ? "You chose Allow, but the agent had already stopped waiting."
            : granted ? "You chose Allow." : "Not allowed: Chrome's permission was declined."));
      };
      row.append(button("Allow", controls, () => decide(true)), button("Deny", controls, () => decide(false)));
      box.appendChild(row);
    }, m.origin);
  }

  function showResult(status, text) {
    ended = endView(status);
    summary.textContent = text;
    resultLabel.textContent = ended.label;
    result.className = "card result " + ended.state;
    result.hidden = false;
    toLatest();
  }

  function onMessage(m) {
    switch (m && m.type) {
      case "narrate": addLog(m.text); break;
      case "ask": showAsk(m); break;
      case "confirm": showConfirm(m); break;
      case "wait_for_user": showWait(m); break;
      case "permission": showPermission(m); break;
      case "permission_cancel": // the worker stopped waiting: this prompt can no longer be answered
        if (pending && pending.origin !== undefined && pending.origin === m.origin) clearPrompt();
        break;
      case "site": runSite = String(m.origin || ""); renderStatus(); break;
      case "status":
        if (m.limit_usd !== undefined && m.limit_usd !== null) lastLimit = m.limit_usd;
        showUsage(m.cost_usd, m.total_usd);
        break;
      case "error": say(String(m.message)); break;
      case "finished":
        clearPrompt();
        if (notice.textContent === STOPPING) say("");
        if (m.cost_usd !== undefined && m.total_usd !== undefined) showUsage(m.cost_usd, m.total_usd);
        showResult(m.status, m.summary ? String(m.summary) : "Finished: " + m.status);
        setActive(false);
        break;
      default: break;
    }
  }

  function connect() {
    port = chrome.runtime.connect({ name: "panel" });
    port.onMessage.addListener(onMessage);
    port.onDisconnect.addListener(() => {
      port = null;
      if (active) {
        clearPrompt();
        say("Lost contact with the extension. The run was stopped.");
        ended = endView("error");
        setActive(false);
      }
      setTimeout(connect, 500);
    });
  }

  async function refreshTab() {
    try { [tab] = await chrome.tabs.query({ active: true, currentWindow: true }); } catch { /* keep the old one */ }
    renderStatus();
  }

  const starter = createStarter({
    chrome, getTab: () => tab, getGoal: () => goal.value, say,
    onBusy: (b) => { startBtn.disabled = b; },
    post: (m) => {
      log.replaceChildren();
      runSite = tab?.url || "";
      ended = null;
      result.hidden = true;
      summary.textContent = "";
      hint.hidden = true;
      activity.hidden = false;
      costRun.textContent = "—";
      setActive(true);
      post(m);
    },
    isConnected: () => port !== null,
  });
  startBtn.addEventListener("click", () => {
    say("");
    // No await before this call: the permission prompt needs the click's user gesture.
    starter();
  });
  stopBtn.addEventListener("click", () => { stopping = true; setActive(true); stopRun({ post, clearPrompt, say }); });

  menuBtn.addEventListener("click", (e) => { e.stopPropagation?.(); setMenu(usage.hidden); });
  usage.addEventListener("click", (e) => e.stopPropagation?.()); // reading it doesn't close it
  document.addEventListener("click", () => setMenu(false));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") setMenu(false); });

  // The page's starting state, set here as well as in the markup.
  setMenu(false);
  result.hidden = true;
  activity.hidden = true;
  setActive(false);

  chrome.tabs.onActivated.addListener(refreshTab);
  chrome.tabs.onUpdated.addListener((id, info) => { if (!tab || id === tab.id || info.url) refreshTab(); });
  refreshTab();
  connect();
}

if (typeof document !== "undefined" && typeof chrome !== "undefined" && chrome.runtime?.connect) init();
