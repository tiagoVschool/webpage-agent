// Page reader and actions for the agent. Plain JS, no dependencies, no DOM access at load time.
// Exposes window.__agent. Shared by the Playwright driver and (later) a Chrome extension.
(() => {
  // Not just `window.__agent`: an element with id="__agent" is reachable under that name too.
  if (typeof window.__agent?.snapshot === "function") return;

  const ATTR = "data-agent-id";
  const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "IFRAME", "SVG", "CANVAS"]);
  const ROLE_ATTRS = new Set(["button", "link", "checkbox", "radio", "tab", "menuitem", "switch", "textbox", "searchbox", "combobox", "option", "slider", "spinbutton"]);
  const MORE = "… (more below — use scroll down)";
  const MORE_ABOVE = "… (more above — use scroll up)";
  const LAYER_SEL = '[role="menu"],[role="dialog"],[role="alertdialog"],dialog[open]';
  const POPUP_SEL = LAYER_SEL + ',[role="listbox"]';
  // Settling. A single-page app (Spotify, say) changes in place after an action: a menu is drawn, a list is
  // filled in, a new page is rendered, with no page load for the driver to wait for. So an action starts a
  // watch on the page, and the next snapshot first waits for what the action set off.
  const QUIET_MS = 800; // no change for this long after an action: the page has caught up
  const FIRST_CHANGE_MS = { click: 1000, type: 1000, select: 1000, scroll: 300 }; // nothing changed by then: done
  const POPUP_MS = 2500; // how long a menu button's menu may take to appear
  const SETTLE_CAP_MS = 4000; // never wait longer than this after an action
  const READ_QUIET_MS = 250; // a snapshot with no action before it waits for a moment of quiet,
  const READ_CAP_MS = 1500; // but no longer than this
  // Card part of the Python sensitive-field regex (guards._SENSITIVE_RE).
  const CARD_RE = /card ?number|credit ?card|cc-?num|expir|\bcvv\b|\bcvc\b|\bcsc\b|security code/i;
  const PAY_FRAME_RE = /stripe|braintree|adyen|paypal|card|payment/i;

  const norm = (s) => (s || "").replace(/\s+/g, " ").trim();
  const clip = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
  const q = (s) => '"' + s.replace(/"/g, '\\"') + '"';

  // Role and name of each numbered element at the last snapshot, to find one the page redrew since.
  let lastSigs = new Map();
  const sigOf = (el) => roleOf(el) + "|" + nameOf(el);

  function byId(id) {
    const n = String(id).replace(/[^0-9]/g, "");
    const el = document.querySelector("[" + ATTR + '="' + n + '"]');
    if (el || !lastSigs.has(n)) return el;
    // Gone: a page that redraws itself replaces elements with copies that carry no number. Use the copy if
    // it is the only element on the page with that role and name, and give it the number.
    const sig = lastSigs.get(n);
    if (sig.endsWith("|")) return null; // no name: nothing to tell copies apart by
    let twin = null;
    for (const c of document.querySelectorAll("a,button,input,select,textarea,[role]")) {
      if (!isInteractive(c) || !visible(c) || sigOf(c) !== sig) continue;
      if (twin) return null;
      twin = c;
    }
    if (!twin || twin.hasAttribute(ATTR)) return null;
    twin.setAttribute(ATTR, n);
    return twin;
  }
  const noEl = (id) => ({ ok: false, error: "no element " + id + " on the current page" });

  function visible(el) {
    if (el.checkVisibility && !el.checkVisibility({ visibilityProperty: true })) return false;
    for (let e = el; e; e = e.parentElement) if (e.getAttribute("aria-hidden") === "true") return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function isInteractive(el) {
    const tag = el.tagName;
    if (tag === "A") return el.hasAttribute("href") || el.hasAttribute("role");
    if (tag === "INPUT") return (el.getAttribute("type") || "").toLowerCase() !== "hidden";
    if (tag === "BUTTON" || tag === "SELECT" || tag === "TEXTAREA") return true;
    const role = el.getAttribute("role");
    return !!role && ROLE_ATTRS.has(role);
  }

  function roleOf(el) {
    const explicit = el.getAttribute("role");
    if (explicit) return explicit;
    const tag = el.tagName;
    if (tag === "A") return "link";
    if (tag === "BUTTON") return "button";
    if (tag === "SELECT") return "combobox";
    if (tag === "TEXTAREA") return "textbox";
    if (tag === "INPUT") {
      const t = (el.getAttribute("type") || "text").toLowerCase();
      if (t === "checkbox" || t === "radio") return t;
      if (t === "submit" || t === "button" || t === "reset" || t === "image") return "button";
      if (t === "search") return "searchbox";
      if (t === "number") return "spinbutton";
      if (t === "range") return "slider";
      return "textbox";
    }
    return "generic";
  }

  // Text of the element's associated labels, without the form controls nested inside them.
  function labelText(el) {
    if (!el.labels) return "";
    const parts = [];
    for (const label of el.labels) {
      const c = label.cloneNode(true);
      c.querySelectorAll("input,select,textarea,button").forEach((n) => n.remove());
      const t = norm(c.textContent);
      if (t) parts.push(t);
    }
    return parts.join(" ");
  }

  function nameOf(el) {
    let s = norm(el.getAttribute("aria-label"));
    if (s) return clip(s, 80);
    const by = el.getAttribute("aria-labelledby");
    if (by) {
      s = norm(by.split(/\s+/).map((i) => (document.getElementById(i) || {}).textContent || "").join(" "));
      if (s) return clip(s, 80);
    }
    s = labelText(el);
    if (s) return clip(s, 80);
    const tag = el.tagName;
    if (tag !== "INPUT" && tag !== "SELECT" && tag !== "TEXTAREA") {
      s = norm(el.innerText || el.textContent);
      if (s) return clip(s, 80);
    }
    if (tag === "INPUT" && /^(submit|button|reset)$/i.test(el.getAttribute("type") || "")) {
      s = norm(el.value);
      if (s) return clip(s, 80);
    }
    s = norm(el.getAttribute("placeholder")) || norm(el.getAttribute("title"));
    if (s) return clip(s, 80);
    if (tag === "INPUT") s = norm(el.getAttribute("alt"));
    else {
      const img = el.querySelector("img[alt]");
      if (img) s = norm(img.getAttribute("alt"));
    }
    return clip(s, 80);
  }

  const isDisabled = (el) => !!el.disabled || el.getAttribute("aria-disabled") === "true";

  function line(el) {
    const role = roleOf(el);
    const tag = el.tagName;
    let s = q(nameOf(el));
    if (tag === "SELECT") {
      const sel = el.selectedOptions[0];
      if (sel) s += " value=" + q(norm(sel.text));
      s += " options=[" + Array.from(el.options).map((o) => q(norm(o.text))).join(", ") + "]";
    } else if (tag === "TEXTAREA" || (tag === "INPUT" && /^(textbox|searchbox|spinbutton)$/.test(role))) {
      const isPw = (el.getAttribute("type") || "").toLowerCase() === "password";
      if (el.value && !isPw) s += " value=" + q(clip(norm(el.value), 80));
    }
    if (tag === "INPUT" && /^(checkbox|radio)$/.test(role) && el.checked) s += " (checked)";
    if (isDisabled(el)) s += " (disabled)";
    return role + " " + s;
  }

  // Open menus and dialogs, outermost only. Sites often add them as the last element of the page,
  // past the snapshot's size cap, so collect() lists them first.
  function openLayers() {
    return Array.from(document.querySelectorAll(LAYER_SEL)).filter(
      (el) => visible(el) && onScreen(el) && !(el.parentElement && el.parentElement.closest(LAYER_SEL))
    );
  }

  // At least partly inside the viewport: a drawer moved off-screen is closed, even if still in the page.
  function onScreen(el) {
    const r = el.getBoundingClientRect();
    return r.right > 0 && r.bottom > 0 && r.left < window.innerWidth && r.top < window.innerHeight;
  }

  // Walk the DOM in order, producing items: {kind: "el"|"heading"|"text", el, text, level}.
  // Open menus and dialogs come first, then the rest of the page without them.
  // Anything entirely above the viewport top is dropped, so a snapshot starts at the scroll position;
  // `above` records whether anything was dropped that way, `scrolled` whether the window or any box
  // inside the page is scrolled down (rects are viewport-relative, so inner scrolling counts too).
  function collect() {
    const items = [];
    let above = false;
    let scrolled = window.scrollY > 0;
    let skip = new Set();
    let buf = [];
    let bufBottom = -Infinity;
    const flush = () => {
      const t = norm(buf.join(" "));
      if (t && bufBottom > 0) items.push({ kind: "text", text: t });
      else if (t) above = true;
      buf = [];
      bufBottom = -Infinity;
    };
    const walk = (node) => {
      if (node.nodeType === Node.TEXT_NODE) {
        const t = norm(node.nodeValue);
        if (!t) return;
        const range = document.createRange();
        range.selectNodeContents(node);
        buf.push(t);
        bufBottom = Math.max(bufBottom, range.getBoundingClientRect().bottom);
        return;
      }
      if (node.nodeType !== Node.ELEMENT_NODE) return;
      const el = node;
      if (skip.has(el) || SKIP_TAGS.has(el.tagName.toUpperCase()) || el.getAttribute("aria-hidden") === "true") return;
      const cs = getComputedStyle(el);
      if (cs.display === "none" || cs.visibility === "hidden") return;
      if (el.tagName === "BR") return flush();
      const inline = /^inline|^contents$/.test(cs.display);
      if (isInteractive(el)) {
        flush();
        const r = el.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) {
          if (r.bottom > 0) items.push({ kind: "el", el });
          else above = true;
        }
        return;
      }
      const m = /^H([1-3])$/.exec(el.tagName);
      if (m && !el.querySelector("a[href],button,input,select,textarea")) {
        flush();
        const t = norm(el.innerText || el.textContent);
        const r = el.getBoundingClientRect();
        if (t && r.width > 0 && r.height > 0) {
          if (r.bottom > 0) items.push({ kind: "heading", text: t, level: +m[1] });
          else above = true;
        }
        return;
      }
      if (!inline) flush();
      if (el.scrollTop > 0) scrolled = true;
      for (const child of el.childNodes) walk(child);
      if (!inline) flush();
    };
    const layers = openLayers();
    for (const layer of layers) {
      walk(layer);
      flush();
    }
    if (items.length) {
      items.unshift({ kind: "text", text: "--- Open menu or dialog ---" });
      items.push({ kind: "text", text: "--- Rest of the page ---" });
    }
    skip = new Set(layers);
    if (document.body) walk(document.body);
    return { items, above, scrolled };
  }

  // ---- settling ----
  let watch = null; // {t0, last, changed, kind, popups, expectPopup, obs, timer}
  const ownStyle = new WeakSet(); // elements whose style our highlight changes: not the page's own changes
  // The page says it is still loading: a "Loading…" or "Searching…" line, a progress bar, a skeleton or spinner.
  const LOADING_SEL = '[aria-busy="true"],[role="progressbar"]:not([aria-valuenow]),[class*="skeleton" i],[class*="spinner" i]';
  // Parts of a page that keep changing on their own (a player's progress bar and clock): not the action's doing.
  const TICKER_SEL = '[role="slider"],[role="progressbar"],progress,input[type="range"]';
  const CLOCK = /^-?\d{1,2}:\d{2}(:\d{2})?$/;
  function ticking(r) {
    const el = r.target.nodeType === Node.ELEMENT_NODE ? r.target : r.target.parentElement;
    if (el && el.closest(TICKER_SEL)) return true;
    if (r.type === "characterData") return CLOCK.test(r.target.nodeValue.trim());
    return r.type === "childList" && r.addedNodes.length === 1 && r.removedNodes.length <= 1
      && r.addedNodes[0].nodeType === Node.TEXT_NODE && CLOCK.test(r.addedNodes[0].nodeValue.trim());
  }
  const LOADING_TEXT = /^(loading|searching|please wait)\s*(\.\.\.|…)?$/i;
  function busy() {
    for (const el of document.querySelectorAll(LOADING_SEL)) if (visible(el) && onScreen(el)) return true;
    const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const t = n.nodeValue.trim();
      if (t.length && t.length <= 24 && LOADING_TEXT.test(t) && n.parentElement && visible(n.parentElement)) return true;
    }
    return false;
  }
  const countPopups = () => Array.from(document.querySelectorAll(POPUP_SEL)).filter((e) => visible(e) && onScreen(e)).length;

  function stopWatch() {
    if (!watch) return;
    watch.obs.disconnect();
    clearTimeout(watch.timer);
    watch = null;
  }

  // kind: "click" | "type" | "select" | "scroll" for an action, "read" for a snapshot with none before it.
  function startWatch(kind, el) {
    stopWatch();
    const t0 = performance.now();
    const w = { t0, last: t0, changed: false, kind, popups: 0, expectPopup: false, obs: null, timer: 0 };
    if (kind === "click" && el) {
      const pop = (el.getAttribute("aria-haspopup") || "").toLowerCase();
      w.expectPopup = pop !== "" && pop !== "false" && el.getAttribute("aria-expanded") !== "true"; // opening, not closing
    }
    if (w.expectPopup) w.popups = countPopups();
    w.obs = new MutationObserver((records) => {
      for (const r of records) {
        if (r.type === "attributes" && (r.attributeName === ATTR || (r.attributeName === "style" && ownStyle.has(r.target)))) continue;
        if (ticking(r)) continue;
        w.changed = true;
        w.last = performance.now();
        return;
      }
    });
    w.obs.observe(document.documentElement, { subtree: true, childList: true, attributes: true, characterData: true });
    w.timer = setTimeout(() => { if (watch === w) stopWatch(); }, 15000); // never read: let it go
    watch = w;
    return w;
  }

  // Resolves once the page has caught up with the last action: it changed and then went quiet, a menu its
  // button opens has appeared, or nothing changed for a while. With no action pending, after a short quiet.
  function settled() {
    // A hidden tab's chained timers can be held back to once a minute: read it as it is (the extension
    // already gives a hidden tab longer to settle).
    if (document.visibilityState === "hidden") {
      stopWatch();
      return Promise.resolve();
    }
    const w = watch || startWatch("read");
    return new Promise((resolve) => {
      const check = () => {
        if (watch !== w) return resolve(); // a newer action took over
        const now = performance.now();
        const age = now - w.t0;
        const still = now - w.last >= (w.kind === "read" ? READ_QUIET_MS : QUIET_MS) && !busy(); // busy() last: it walks the page
        let done;
        if (w.kind === "read") done = still || age >= READ_CAP_MS;
        else if (age >= SETTLE_CAP_MS) done = true;
        else if (w.expectPopup && age < POPUP_MS && countPopups() <= w.popups) done = false;
        else if (w.changed) done = still;
        else done = age >= FIRST_CHANGE_MS[w.kind];
        if (done) {
          stopWatch();
          resolve();
        } else setTimeout(check, 80);
      };
      check();
    });
  }

  async function snapshot(maxChars) {
    await settled();
    return snapshotNow(maxChars);
  }

  function snapshotNow(maxChars) {
    maxChars = maxChars || 8000;
    document.querySelectorAll("[" + ATTR + "]").forEach((e) => e.removeAttribute(ATTR));
    lastSigs = new Map();
    const url = location.href;
    const title = document.title;
    let out = "URL: " + clip(url, 300) + "\nTitle: " + clip(title, 200) + "\n\n";
    const { items, above, scrolled } = collect();
    if (above && scrolled) out += MORE_ABOVE + "\n";
    let n = 0;
    let truncated = false;
    for (const it of items) {
      let text;
      if (it.kind === "heading") text = "#".repeat(it.level) + " " + it.text;
      else if (it.kind === "text") text = it.text;
      else text = "[" + (n + 1) + "] " + line(it.el);
      const room = maxChars - out.length - MORE.length - 2;
      if (text.length > room) {
        if (it.kind !== "el" && room > 40) text = clip(text, room);
        else {
          truncated = true;
          break;
        }
      }
      if (it.kind === "el") {
        n += 1;
        it.el.setAttribute(ATTR, String(n));
        lastSigs.set(String(n), sigOf(it.el));
      }
      out += text + "\n";
    }
    if (truncated) out += MORE;
    return { text: out, url, title };
  }

  // Visible text of the element; for a dropdown, the selected option (a closed list shows only that).
  function textOf(el) {
    if (el.tagName === "SELECT") {
      const sel = el.selectedOptions[0];
      return clip(norm(sel ? sel.text : ""), 200);
    }
    return clip(norm(el.innerText || ""), 200);
  }

  // The browser-resolved absolute URL of a link ("" when there is no href attribute).
  function hrefOf(el, tag, role) {
    if (tag !== "a" && role !== "link") return "";
    if (!el.hasAttribute("href")) return "";
    if (tag === "a" && typeof el.href === "string") return el.href;
    try {
      return new URL(el.getAttribute("href"), document.baseURI).href;
    } catch (e) {
      return "";
    }
  }

  function describe(id) {
    const el = byId(id);
    if (!el) return null;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute("type") || "").toLowerCase();
    const hasForm = !!(el.form || el.closest("form"));
    const submitBtn = tag === "button" && (type === "submit" || type === "") && hasForm;
    const submitInput = tag === "input" && (type === "submit" || type === "image");
    const role = roleOf(el);
    return {
      tag,
      role,
      name: nameOf(el),
      text: textOf(el),
      href: hrefOf(el, tag, role),
      rawHref: tag === "a" || role === "link" ? el.getAttribute("href") || "" : "",
      type,
      value: typeof el.value === "string" ? el.value : "",
      title: el.getAttribute("title") || "",
      disabled: isDisabled(el),
      isSubmit: submitBtn || submitInput,
      inForm: hasForm,
      autocomplete: el.getAttribute("autocomplete") || "",
      fieldName: el.getAttribute("name") || "",
      fieldId: el.getAttribute("id") || "",
      placeholder: el.getAttribute("placeholder") || "",
      label: labelText(el),
    };
  }

  // True when a visible form control, or a visible embedded payment frame, asks for card details.
  function hasPaymentFields() {
    for (const el of document.querySelectorAll("input,select,textarea")) {
      if (!visible(el)) continue;
      if ((el.getAttribute("autocomplete") || "").trim().toLowerCase().startsWith("cc-")) return true;
      const texts = [labelText(el), nameOf(el), el.getAttribute("name"), el.getAttribute("id"), el.getAttribute("placeholder")];
      if (texts.some((t) => t && CARD_RE.test(t))) return true;
    }
    for (const f of document.querySelectorAll("iframe")) {
      if (!visible(f)) continue;
      if (PAY_FRAME_RE.test(f.getAttribute("src") || "") || PAY_FRAME_RE.test(f.getAttribute("title") || "")) return true;
    }
    return false;
  }

  function pageInfo() {
    let heading = "";
    for (const h of document.querySelectorAll("h1")) {
      if (visible(h)) {
        heading = norm(h.innerText || h.textContent);
        break;
      }
    }
    return { url: location.href, title: document.title, heading, paymentFields: hasPaymentFields() };
  }

  // What a real mouse click sends, in order. Some menus open on pointerdown or mousedown and ignore a bare
  // click event; the browser also moves focus on mousedown unless the page prevents it.
  function press(el) {
    const r = el.getBoundingClientRect();
    const at = { bubbles: true, cancelable: true, composed: true, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, button: 0 };
    const ptr = { ...at, pointerId: 1, pointerType: "mouse", isPrimary: true };
    el.dispatchEvent(new PointerEvent("pointerover", ptr));
    el.dispatchEvent(new MouseEvent("mouseover", at));
    const down = el.dispatchEvent(new PointerEvent("pointerdown", { ...ptr, buttons: 1 }));
    const mdown = el.dispatchEvent(new MouseEvent("mousedown", { ...at, buttons: 1 }));
    if (down && mdown && el.isConnected && typeof el.focus === "function") el.focus({ preventScroll: true });
    if (el.isConnected) {
      el.dispatchEvent(new PointerEvent("pointerup", ptr));
      el.dispatchEvent(new MouseEvent("mouseup", at));
      el.click();
    }
  }

  function click(id) {
    const el = byId(id);
    if (!el) return noEl(id);
    if (isDisabled(el)) return { ok: false, error: "element " + id + " is disabled" };
    el.scrollIntoView({ block: "center", inline: "nearest" });
    startWatch("click", el);
    setTimeout(() => press(el), 0);
    return { ok: true };
  }

  function type(id, text, pressEnter) {
    const el = byId(id);
    if (!el) return noEl(id);
    if (isDisabled(el)) return { ok: false, error: "element " + id + " is disabled" };
    const proto =
      el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : el.tagName === "INPUT" ? HTMLInputElement.prototype : null;
    if (!proto) return { ok: false, error: "element " + id + " is not a text field" };
    el.scrollIntoView({ block: "center", inline: "nearest" });
    startWatch("type", el);
    el.focus();
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, text);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    if (pressEnter) {
      const opts = { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true };
      const notPrevented = el.dispatchEvent(new KeyboardEvent("keydown", opts));
      el.dispatchEvent(new KeyboardEvent("keypress", opts));
      el.dispatchEvent(new KeyboardEvent("keyup", opts));
      const form = el.form || el.closest("form");
      if (form && notPrevented && el.tagName !== "TEXTAREA") setTimeout(() => form.requestSubmit(), 0);
    }
    return { ok: true };
  }

  function select(id, optionText) {
    const el = byId(id);
    if (!el) return noEl(id);
    if (el.tagName !== "SELECT") return { ok: false, error: "element " + id + " is not a dropdown" };
    if (isDisabled(el)) return { ok: false, error: "element " + id + " is disabled" };
    const want = norm(optionText).toLowerCase();
    const opts = Array.from(el.options);
    const text = (o) => norm(o.text).toLowerCase();
    const match =
      opts.find((o) => text(o) === want) || opts.find((o) => text(o).startsWith(want)) || opts.find((o) => text(o).includes(want));
    if (!match) {
      return { ok: false, error: "no option matching '" + optionText + "'; options: " + opts.map((o) => "'" + norm(o.text) + "'").join(", ") };
    }
    if (match.disabled) return { ok: false, error: "option '" + norm(match.text) + "' is disabled" };
    startWatch("select", el);
    el.focus();
    el.selectedIndex = match.index;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return { ok: true };
  }

  // A visible box with its own vertical scrollbar that can still move that way (sign: 1 down, -1 up).
  function canScroll(el, sign) {
    if (el.scrollHeight <= el.clientHeight) return false;
    if (!/^(auto|scroll)$/.test(getComputedStyle(el).overflowY)) return false;
    if (sign > 0 ? el.scrollTop + el.clientHeight >= el.scrollHeight - 1 : el.scrollTop <= 0) return false;
    return visible(el);
  }

  // The box a web app scrolls instead of the window: the largest one under the viewport centre,
  // else the largest anywhere.
  function innerScroller(sign) {
    const cx = window.innerWidth / 2;
    const cy = window.innerHeight / 2;
    let centred = null;
    let any = null;
    for (const el of document.body ? document.body.querySelectorAll("*") : []) {
      if (!canScroll(el, sign)) continue;
      const r = el.getBoundingClientRect();
      const area = r.width * r.height;
      if (!any || area > any.area) any = { el, area };
      const underCentre = r.left <= cx && cx <= r.right && r.top <= cy && cy <= r.bottom;
      if (underCentre && (!centred || area > centred.area)) centred = { el, area };
    }
    return (centred || any || {}).el || null;
  }

  // What a mouse wheel at the viewport centre would move: the innermost box there that can still scroll
  // that way. elementFromPoint respects stacking, so a drawer drawn over the page wins over the page.
  function scrollerAtCentre(sign) {
    let el = document.elementFromPoint(window.innerWidth / 2, window.innerHeight / 2);
    for (; el && el !== document.body && el !== document.documentElement; el = el.parentElement) {
      if (canScroll(el, sign)) return el;
    }
    return null;
  }

  // The largest box that can scroll inside the open menu or dialog on top (the last one), if any.
  function layerScroller(sign) {
    const layers = openLayers();
    for (let i = layers.length - 1; i >= 0; i--) {
      let best = null;
      for (const el of [layers[i], ...layers[i].querySelectorAll("*")]) {
        if (!canScroll(el, sign) || !onScreen(el)) continue;
        const r = el.getBoundingClientRect();
        if (!best || r.width * r.height > best.area) best = { el, area: r.width * r.height };
      }
      if (best) return best.el;
    }
    return null;
  }

  function scrollBox(box, sign) {
    if (!box) return false;
    const top = box.scrollTop;
    box.scrollBy({ top: Math.round(box.clientHeight * 0.8) * sign, left: 0, behavior: "instant" });
    return box.scrollTop !== top;
  }

  // An open menu or dialog first (it is what the page shows on top), then the window, then the box a
  // mouse wheel at the centre would move, then the largest box.
  function scroll(direction) {
    if (direction !== "up" && direction !== "down") return { ok: false, error: "direction must be 'up' or 'down'" };
    const sign = direction === "down" ? 1 : -1;
    startWatch("scroll", null); // a list may load more as it scrolls
    if (scrollBox(layerScroller(sign), sign)) return { ok: true };
    const before = window.scrollY;
    window.scrollBy({ top: Math.round(window.innerHeight * 0.8) * sign, left: 0, behavior: "instant" });
    if (window.scrollY !== before) return { ok: true };
    if (scrollBox(scrollerAtCentre(sign) || innerScroller(sign), sign)) return { ok: true };
    return { ok: false, error: "nothing to scroll" };
  }

  function highlight(id, ms) {
    const el = byId(id);
    if (!el) return;
    el.scrollIntoView({ block: "center", inline: "nearest" });
    ownStyle.add(el);
    const prev = [el.style.outline, el.style.outlineOffset];
    el.style.outline = "3px solid #e11d48";
    el.style.outlineOffset = "2px";
    setTimeout(() => {
      el.style.outline = prev[0];
      el.style.outlineOffset = prev[1];
    }, ms || 600);
  }

  window.__agent = { snapshot, describe, pageInfo, click, type, select, scroll, highlight };
})();
