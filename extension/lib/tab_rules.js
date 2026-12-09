// Pure tab-following rules. No chrome.* or DOM access.

export function shouldAdoptTab({ acting, openerTabId, agentTabId }) {
  return acting === true && openerTabId === agentTabId;
}

export function goBackTarget({ canGoBack, openerTabId, openerExists }) {
  if (canGoBack) return "history";
  if (openerTabId !== undefined && openerExists) return "opener";
  return "stay";
}

export function settleDone({ status, msSinceLastEvent }) {
  return status === "complete" && msSinceLastEvent >= 300;
}
