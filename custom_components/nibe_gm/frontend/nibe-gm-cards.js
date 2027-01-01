/*
 * Own card of the NIBE start value automation: the animated status at the top of
 * the overview. No dependencies, no network access, nothing is written. All texts
 * come from the dashboard configuration and are set as plain text.
 */
const STYLE = `
  :host { display: block; height: 100%; }
  ha-card {
    position: relative; overflow: hidden; height: 100%; border: none;
    color: var(--ink); padding: 26px 28px 62px; box-sizing: border-box;
    background: linear-gradient(120deg, var(--a), var(--b), var(--c), var(--a));
    background-size: 300% 300%;
    animation: drift 24s ease-in-out infinite, rise .6s ease-out both;
    transition: box-shadow .3s ease;
    box-shadow: 0 6px 24px -12px var(--b);
  }
  /* Text needs a contrast of 4.5 to 1 on every color. White cannot do that on yellow. */
  ha-card { --ink: #ffffff; --chip: rgba(0,0,0,.14); --chip-hover: rgba(0,0,0,.26); }
  ha-card.good { --a: #0b7a52; --b: #0c7d72; --c: #1a75a1; }
  ha-card.notice {
    --a: #f0a030; --b: #f7bd45; --c: #f0ad58;
    --ink: #2b1c00; --chip: rgba(255,255,255,.3); --chip-hover: rgba(255,255,255,.5);
  }
  ha-card.problem { --a: #bd2f3a; --b: #bf4826; --c: #b02a5c; }
  ha-card.unknown { --a: #52667b; --b: #5d7186; --c: #546f8d; }
  .top { display: flex; align-items: center; gap: 16px; }
  .orb {
    flex: none; width: 56px; height: 56px; border-radius: 50%;
    display: grid; place-items: center; background: rgba(255,255,255,.2);
    box-shadow: 0 0 0 0 rgba(255,255,255,.45); animation: breathe 4s ease-in-out infinite;
  }
  .orb ha-icon { --mdc-icon-size: 32px; }
  .running .orb { animation: pulse 2.4s ease-out infinite; }
  .running .orb ha-icon { animation: spin 2.2s linear infinite; }
  .defrost .orb ha-icon { animation: sway 2s ease-in-out infinite; }
  h2 { margin: 0; font-size: 1.75rem; line-height: 1.2; font-weight: 600; letter-spacing: -0.01em; }
  .mode { font-size: .875rem; margin-top: 2px; }
  p { margin: 16px 0 0; line-height: 1.5; font-size: 1rem; max-width: 70ch; }
  ul { margin: 6px 0 0; padding-left: 20px; line-height: 1.5; }
  .chips { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 16px; }
  .chip {
    display: flex; align-items: center; gap: 6px; padding: 6px 12px;
    border-radius: 999px; background: var(--chip);
    backdrop-filter: blur(4px); cursor: pointer; font-size: .875rem;
    transition: background .25s ease, transform .25s ease;
  }
  .chip:hover, .chip:focus-visible { background: var(--chip-hover); transform: translateY(-1px); outline: none; }
  .chip ha-icon { --mdc-icon-size: 18px; }
  .chip b { font-weight: 600; display: inline-block; }
  .chip b.bump { animation: bump .6s ease-out; }
  .waves { position: absolute; left: 0; right: 0; bottom: 0; height: 46px; pointer-events: none; }
  .waves svg { position: absolute; bottom: 0; width: 200%; height: 100%; }
  .waves .one { opacity: .22; animation: flow 16s linear infinite; }
  .waves .two { opacity: .14; animation: flow 26s linear infinite reverse; }
  .running .waves .one { animation-duration: 7s; opacity: .3; }
  .running .waves .two { animation-duration: 11s; opacity: .2; }
  @keyframes drift { 0%,100% { background-position: 0% 50%; } 50% { background-position: 100% 50%; } }
  @keyframes rise { from { opacity: 0; transform: translateY(8px); } to { opacity: 1; transform: none; } }
  @keyframes breathe { 0%,100% { transform: scale(1); } 50% { transform: scale(1.05); } }
  @keyframes pulse { 0% { box-shadow: 0 0 0 0 rgba(255,255,255,.45); } 100% { box-shadow: 0 0 0 18px rgba(255,255,255,0); } }
  @keyframes spin { to { transform: rotate(360deg); } }
  @keyframes sway { 0%,100% { transform: rotate(-10deg); } 50% { transform: rotate(10deg); } }
  @keyframes bump { 0% { transform: translateY(4px); opacity: .3; } 100% { transform: none; opacity: 1; } }
  @keyframes flow { to { transform: translateX(-50%); } }
  @media (prefers-reduced-motion: reduce) {
    ha-card, .orb, .orb ha-icon, .waves svg, .chip b.bump { animation: none !important; }
  }
`;
const WAVE = "M0 30 Q 75 6 150 30 T 300 30 T 450 30 T 600 30 T 750 30 T 900 30 T 1050 30 T 1200 30 V 60 H 0 Z";
const LEVELS = ["good", "notice", "problem"];

class NibeGmHero extends HTMLElement {
  setConfig(config) {
    if (!config || !config.entity) throw new Error("entity is required");
    this._config = config;
    this._built = false;
    this._shown = null;
    this._sources = [config.entity, config.frequency, config.defrost,
      ...(config.chips || []).map((chip) => chip.entity)].filter(Boolean);
  }

  getCardSize() { return 4; }

  getGridOptions() { return { columns: 12, min_columns: 6 }; }

  set hass(hass) {
    this._hass = hass;
    if (!this._built) this._build();
    // Home Assistant calls this for every change of any entity. The function that
    // writes a state is a new one after a change of the language or the units.
    const shown = [hass.formatEntityState, ...this._sources.map((id) => hass.states[id])];
    if (this._shown && shown.every((item, index) => item === this._shown[index])) return;
    this._shown = shown;
    this._update();
  }

  _element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  _build() {
    const root = this.shadowRoot || this.attachShadow({ mode: "open" });
    root.replaceChildren();
    const style = document.createElement("style");
    style.textContent = STYLE;
    this._card = document.createElement("ha-card");
    const top = this._element("div", "top");
    const orb = this._element("div", "orb");
    this._icon = document.createElement("ha-icon");
    orb.append(this._icon);
    const head = this._element("div");
    this._title = this._element("h2");
    this._mode = this._element("div", "mode");
    head.append(this._title, this._mode);
    top.append(orb, head);
    this._text = this._element("p");
    this._aside = this._element("p");
    this._list = this._element("ul");
    this._chips = this._element("div", "chips");
    this._values = new Map();
    for (const chip of this._config.chips || []) {
      const node = this._element("div", "chip");
      node.tabIndex = 0;
      node.setAttribute("role", "button");
      const icon = document.createElement("ha-icon");
      icon.setAttribute("icon", chip.icon);
      const value = this._element("b");
      node.append(icon, this._element("span", "", chip.name), value);
      const open = () => this.dispatchEvent(new CustomEvent("hass-more-info", {
        bubbles: true, composed: true, detail: { entityId: chip.entity },
      }));
      node.addEventListener("click", open);
      node.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        // Otherwise the space bar would scroll the page as well.
        event.preventDefault();
        open();
      });
      this._chips.append(node);
      this._values.set(chip.entity, value);
    }
    const waves = this._element("div", "waves");
    for (const name of ["one", "two"]) {
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("viewBox", "0 0 1200 60");
      svg.setAttribute("preserveAspectRatio", "none");
      svg.setAttribute("class", name);
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", WAVE);
      path.setAttribute("fill", "#fff");
      svg.append(path);
      waves.append(svg);
    }
    this._card.append(top, this._text, this._aside, this._list, this._chips, waves);
    root.append(style, this._card);
    this._built = true;
  }

  _number(entity) {
    const state = entity && this._hass.states[entity];
    const value = state ? Number(state.state) : NaN;
    return Number.isFinite(value) ? value : null;
  }

  _update() {
    const hass = this._hass;
    const config = this._config;
    const labels = config.labels || {};
    const summary = hass.states[config.entity];
    const level = summary && LEVELS.includes(summary.state) ? summary.state : "unknown";
    // A local connection reports the defrost as a word, myUplink as a number.
    const melting = config.defrost && hass.states[config.defrost];
    const word = melting ? String(melting.state).trim().toLowerCase() : "";
    const defrost = (this._number(config.defrost) || 0) > 0
      || (config.defrost_words || []).includes(word);
    // Without a reading of the compressor, the card says nothing about it.
    const frequency = this._number(config.frequency);
    const known = defrost || frequency !== null;
    const running = !defrost && (frequency || 0) > 0;
    this._card.className = [level, running ? "running" : "", defrost ? "defrost" : ""].join(" ");
    this._icon.setAttribute("icon", defrost ? "mdi:snowflake-melt" : running ? "mdi:fan" : "mdi:heat-pump-outline");
    this._title.textContent = labels[level] || "";
    const mode = defrost ? labels.defrosting : running ? labels.running : labels.idle;
    this._mode.textContent = (known && mode) || "";
    const attributes = summary ? summary.attributes : {};
    const text = attributes.text || labels.waiting || "";
    this._text.textContent = text;
    const odd = (attributes.checks || []).filter((row) => row.icon === "⚠️" || row.icon === "❗");
    this._aside.textContent = odd.length ? (level === "good" ? labels.aside_good : labels.aside_off) || "" : "";
    this._aside.style.display = odd.length ? "" : "none";
    this._list.replaceChildren(...odd.map((row) => {
      const hint = row.hint && !text.includes(row.hint) ? `. ${row.hint}` : "";
      return this._element("li", "", `${row.icon} ${row.name}: ${row.value} · ${row.guide}${hint}`);
    }));
    for (const [entity, node] of this._values) {
      const state = hass.states[entity];
      const shown = state ? hass.formatEntityState(state) : "–";
      if (node.textContent !== shown) {
        node.textContent = shown;
        node.classList.remove("bump");
        void node.offsetWidth;
        node.classList.add("bump");
      }
    }
  }
}

if (!customElements.get("nibe-gm-hero")) customElements.define("nibe-gm-hero", NibeGmHero);
