// Runs the status card without a browser and prints what it shows as JSON.
// Usage: node hero.mjs <path of nibe-gm-cards.js>
import { pathToFileURL } from "node:url";

class Node {
  constructor(tag) {
    this.tag = tag;
    this.className = "";
    this.textContent = "";
    this.style = {};
    this.attributes = {};
    this.children = [];
    this.tabIndex = -1;
    this.offsetWidth = 0;
    this.classList = { add() {}, remove() {} };
  }
  setAttribute(name, value) { this.attributes[name] = value; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  addEventListener(name, handler) { this.handlers = { ...this.handlers, [name]: handler }; }
}

let card;
const opened = [];
globalThis.CustomEvent = class {
  constructor(_name, options) { this.detail = options.detail; }
};
globalThis.HTMLElement = class {
  attachShadow() { this.shadowRoot = new Node("shadow"); return this.shadowRoot; }
  dispatchEvent(event) { opened.push(event.detail.entityId); }
};
globalThis.document = {
  createElement: (tag) => new Node(tag),
  createElementNS: (_space, tag) => new Node(tag),
};
globalThis.customElements = { get: () => undefined, define: (_name, cls) => { card = cls; } };

await import(pathToFileURL(process.argv[2]).href);

const LABELS = {
  good: "GOOD", notice: "NOTICE", problem: "PROBLEM", unknown: "UNKNOWN",
  waiting: "WAITING", aside_good: "ASIDE", aside_off: "OFF",
  running: "RUNNING", idle: "IDLE", defrosting: "DEFROSTING",
};

function show(states, config = {}) {
  const element = new card();
  element.setConfig({
    entity: "sensor.summary",
    frequency: "sensor.frequency",
    defrost: "sensor.defrost",
    defrost_words: ["active", "active defrost"],
    chips: [{ entity: "sensor.outdoor", name: "Outdoors", icon: "mdi:thermometer" }],
    labels: LABELS,
    ...config,
  });
  element.hass = {
    states: Object.fromEntries(
      Object.entries(states).map(([id, value]) => [
        id,
        typeof value === "object" ? value : { state: value, attributes: {} },
      ]),
    ),
    formatEntityState: (state) => `${state.state} °C`,
  };
  const [, value] = element._chips.children[0].children.slice(1);
  return {
    level: element._card.className.trim().split(/\s+/)[0],
    title: element._title.textContent,
    mode: element._mode.textContent,
    icon: element._icon.attributes.icon,
    text: element._text.textContent,
    aside: element._aside.textContent,
    rows: element._list.children.map((row) => row.textContent),
    chip: value.textContent,
  };
}

// Which keys open the history of a value, and which of them would also scroll the page
function keys() {
  const element = new card();
  element.setConfig({
    entity: "sensor.summary", labels: LABELS,
    chips: [{ entity: "sensor.outdoor", name: "Outdoors", icon: "mdi:thermometer" }],
  });
  element.hass = { states: {}, formatEntityState: () => "" };
  const chip = element._chips.children[0];
  return Object.fromEntries(["Enter", " ", "a"].map((key) => {
    opened.length = 0;
    let stopped = false;
    chip.handlers.keydown({ key, preventDefault() { stopped = true; } });
    return [key, [opened.length, stopped]];
  }));
}

// How often the card draws: first time, same states again, another entity, own entity,
// another way to write a state
function draws() {
  const element = new card();
  element.setConfig({
    entity: "sensor.summary", labels: LABELS,
    chips: [{ entity: "sensor.outdoor", name: "Outdoors", icon: "mdi:thermometer" }],
  });
  let count = 0;
  const update = element._update;
  element._update = function counted() { count += 1; update.call(this); };
  const states = {
    "sensor.summary": { state: "good", attributes: {} },
    "sensor.outdoor": { state: "1", attributes: {} },
  };
  const write = (state) => state.state;
  const steps = [
    { states, formatEntityState: write },
    { states: { ...states }, formatEntityState: write },
    { states: { ...states, "light.other": { state: "on", attributes: {} } }, formatEntityState: write },
    { states: { ...states, "sensor.outdoor": { state: "2", attributes: {} } }, formatEntityState: write },
    { states: { ...states, "sensor.outdoor": { state: "2", attributes: {} } }, formatEntityState: () => "x" },
  ];
  return steps.map((hass) => { element.hass = hass; return count; });
}

const script = "<img src=x onerror=alert(1)>";
console.log(JSON.stringify({
  keys: keys(),
  draws: draws(),
  running: show({
    "sensor.summary": { state: "good", attributes: { text: "Fine.", checks: [] } },
    "sensor.frequency": "42", "sensor.defrost": "0", "sensor.outdoor": "3.5",
  }),
  resting: show({ "sensor.summary": "good", "sensor.frequency": "0", "sensor.defrost": "0.0" }),
  defrost_number: show({ "sensor.summary": "good", "sensor.frequency": "30", "sensor.defrost": "1.0" }),
  defrost_word: show({ "sensor.summary": "good", "sensor.frequency": "30", "sensor.defrost": " Active Defrost " }),
  no_defrost_word: show({ "sensor.summary": "good", "sensor.frequency": "30", "sensor.defrost": "no defrost" }),
  offline: show({ "sensor.summary": "unavailable", "sensor.frequency": "unavailable" }),
  no_frequency: show({ "sensor.summary": "notice" }, { frequency: null, defrost: null }),
  odd: show({
    "sensor.summary": {
      state: "problem",
      attributes: {
        text: script,
        checks: [
          { icon: "✅", name: "A", value: "1", guide: "2", hint: "" },
          { icon: "❗", name: "B", value: "3", guide: "4", hint: "Do this" },
          { icon: "⚠️", name: script, value: "5", guide: "6", hint: script },
        ],
      },
    },
    "sensor.frequency": "0",
  }),
}));
