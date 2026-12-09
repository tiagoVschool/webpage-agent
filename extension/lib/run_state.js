// Pure logic for the side panel / service worker. No chrome.* or DOM access.

const NOT_A_SITE = "Open the site you want to use in this tab, then press Start";

function parse(url) {
  try {
    return new URL(url);
  } catch {
    return null;
  }
}

export function startDecision(tabUrl) {
  const u = parse(tabUrl);
  if (u && (u.protocol === "http:" || u.protocol === "https:")) return { ok: true };
  return { ok: false, message: NOT_A_SITE };
}

export function originOf(url) {
  const u = parse(url);
  return u ? u.origin : "";
}

export function needsPermission(url, grantedOrigins) {
  return !grantedOrigins.includes(originOf(url));
}

const COMMANDS = new Set(["snapshot", "describe", "click", "type", "select", "scroll", "go_back", "go_to", "text"]);
const PANEL = new Set(["narrate", "ask", "confirm", "wait_for_user"]);

export function routeHostMessage(msg) {
  const type = msg && msg.type;
  if (COMMANDS.has(type)) return "command";
  if (PANEL.has(type)) return "panel";
  if (type === "status") return "status";
  if (type === "finished") return "finished";
  return "unknown";
}

// Mirrors webpage_agent/guards.py is_forbidden_url.
const FORBIDDEN_SEGMENT = /^(account|accounts|settings|preferences)([^a-z].*)?$/;

function decode(seg) {
  try {
    return decodeURIComponent(seg);
  } catch {
    return seg;
  }
}

export function isForbiddenUrl(url) {
  const u = parse(url);
  if (!u) return false;
  if (u.hostname.startsWith("accounts.")) return true;
  return u.pathname.split("/").some((seg) =>
    FORBIDDEN_SEGMENT.test(decode(seg).toLowerCase().split(";", 1)[0]));
}
