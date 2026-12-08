// Shared data and helpers for the demo site. Everything renders synchronously.
(function () {
  const PRODUCTS = [
    { id: "milk-2pct", name: "Hillside Dairy 2% Reduced Fat Milk", category: "Dairy",
      tags: "2% 2 percent reduced fat milk",
      variants: [{ label: "Half-gallon", price: 3.99, stock: true }, { label: "Quart", price: 2.29, stock: true }] },
    { id: "milk-whole", name: "Hillside Dairy Whole Milk", category: "Dairy", tags: "milk",
      variants: [{ label: "Gallon", price: 6.49, stock: true }, { label: "Half-gallon", price: 3.79, stock: true }] },
    { id: "milk-1pct", name: "Hillside Dairy 1% Low Fat Milk", category: "Dairy", tags: "milk",
      variants: [{ label: "Gallon", price: 6.29, stock: true }, { label: "Half-gallon", price: 3.59, stock: true }] },
    { id: "milk-skim", name: "Hillside Dairy Skim Milk", category: "Dairy", tags: "milk",
      variants: [{ label: "Gallon", price: 5.99, stock: false }, { label: "Half-gallon", price: 3.49, stock: false }] },
    { id: "eggs-brown", name: "Sunny Acres Large Brown Eggs", category: "Eggs", tags: "",
      variants: [{ label: "Dozen", price: 5.49, stock: true }, { label: "Half dozen", price: 3.29, stock: true }] },
    { id: "honey-wildflower", name: "Wildflower Honey", category: "Pantry", tags: "",
      variants: [{ label: "12 oz jar", price: 8.99, stock: true }, { label: "24 oz jar", price: 15.99, stock: true }] },
    { id: "bread-sourdough", name: "Country Sourdough Loaf", category: "Bakery", tags: "",
      variants: [{ label: "Loaf", price: 6.50, stock: true }] },
    { id: "apples-honeycrisp", name: "Honeycrisp Apples", category: "Produce", tags: "",
      variants: [{ label: "1 lb", price: 2.99, stock: true }, { label: "3 lb bag", price: 7.99, stock: true }] },
    { id: "tomatoes-heirloom", name: "Heirloom Tomatoes", category: "Produce", tags: "",
      variants: [{ label: "1 lb", price: 4.49, stock: true }] },
  ];
  const CATEGORIES = ["Dairy", "Eggs", "Bakery", "Produce", "Pantry"];
  const CART_KEY = "gvfm-cart";
  const ORDERS_KEY = "gvfm-orders";

  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "text") el.textContent = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (v === true) el.setAttribute(k, "");
      else if (v !== false && v != null) el.setAttribute(k, v);
    }
    for (const c of children) el.append(c);
    return el;
  }
  const money = (n) => n.toFixed(2);
  const param = (name) => new URLSearchParams(location.search).get(name) || "";
  const product = (id) => PRODUCTS.find((p) => p.id === id);

  function getCart() {
    try { return JSON.parse(localStorage.getItem(CART_KEY)) || []; } catch (e) { return []; }
  }
  function cartCount() { return getCart().reduce((n, l) => n + l.qty, 0); }
  function setCart(cart) {
    localStorage.setItem(CART_KEY, JSON.stringify(cart));
    const link = document.getElementById("cart-link");
    if (link) link.textContent = `Cart (${cartCount()})`;
  }
  function addToCart(id, variant, qty) {
    const cart = getCart();
    const line = cart.find((l) => l.id === id && l.variant === variant);
    if (line) line.qty += qty; else cart.push({ id, variant, qty });
    setCart(cart);
  }
  function lineInfo(line) {
    const p = product(line.id);
    const v = p.variants.find((x) => x.label === line.variant);
    return { name: p.name, variant: v.label, qty: line.qty, total: v.price * line.qty };
  }
  function cartTotal() { return getCart().reduce((s, l) => s + lineInfo(l).total, 0); }
  function lineText(line) {
    const i = lineInfo(line);
    return `${i.name} — ${i.variant} × ${i.qty} — $${money(i.total)}`;
  }

  function renderHeader(q) {
    document.getElementById("site-header").append(
      h("a", { class: "brand", href: "index.html", text: "Green Valley Farmers Market" }),
      h("form", { action: "search.html" },
        h("input", { type: "text", name: "q", "aria-label": "Search products", value: q || "" }),
        h("button", { type: "submit", text: "Search" })),
      h("a", { id: "cart-link", href: "cart.html", text: `Cart (${cartCount()})` }));
  }

  function matches(p, q) {
    const hay = `${p.name} ${p.category} ${p.tags}`.toLowerCase();
    return q.toLowerCase().split(/\s+/).filter(Boolean).every((w) => hay.includes(w));
  }
  function productList(list) {
    const ul = h("ul", { class: "list" });
    for (const p of list) {
      ul.append(h("li", {}, h("a", { href: `product.html?id=${encodeURIComponent(p.id)}`, text: p.name })));
    }
    return ul;
  }

  function placeOrder() {
    const orders = JSON.parse(localStorage.getItem(ORDERS_KEY) || "[]");
    const number = 1001 + orders.length;
    orders.push({ number, lines: getCart() });
    localStorage.setItem(ORDERS_KEY, JSON.stringify(orders));
    setCart([]);
    location.href = `confirmation.html?order=DEMO-${number}`;
  }

  window.GVFM = { PRODUCTS, CATEGORIES, h, money, param, product, getCart, setCart, addToCart,
    cartTotal, lineText, renderHeader, matches, productList, placeOrder };
})();
