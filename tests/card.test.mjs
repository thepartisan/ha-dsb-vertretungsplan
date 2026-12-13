// Card tests: `node --test tests/*.mjs` – no npm dependencies.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const COMPONENT = new URL("../custom_components/dsb_vertretungsplan/", import.meta.url);
const SOURCE = readFileSync(new URL("www/dsb-vertretungsplan-card.js", COMPONENT), "utf8");
const MANIFEST = JSON.parse(readFileSync(new URL("manifest.json", COMPONENT), "utf8"));

const PLAN = "sensor.dsb_vertretungsplan";
const CLASS = "sensor.dsb_vertretungen_06b";

const defined = {};
vm.runInNewContext(SOURCE, {
  console: { info() {}, error() {} },
  window: {},
  setInterval, clearInterval,
  HTMLElement: class {
    attachShadow() { return (this.shadowRoot = { innerHTML: "" }); }
    appendChild(child) { this.child = child; }
    dispatchEvent(event) { this.events = [...(this.events || []), event]; }
  },
  document: { createElement: () => ({ addEventListener(type, fn) { this[type] = fn; } }) },
  customElements: { get: (n) => defined[n], define: (n, c) => (defined[n] = c) },
  CustomEvent: class { constructor(type, init) { Object.assign(this, { type, ...init }); } },
});
const Card = defined["dsb-vertretungsplan-card"];
const Editor = defined["dsb-vertretungsplan-card-editor"];

function makeHass({ classSensor = true, unavailable = false, entries = [] } = {}) {
  const calls = [];
  const attrs = (a) => (unavailable ? {} : a);
  const state = (n) => (unavailable ? "unavailable" : String(n));
  const hass = {
    calls,
    states: { [PLAN]: { state: state(5), attributes: attrs({ days_ahead: 3 }) } },
    entities: { [PLAN]: { platform: "dsb_vertretungsplan", translation_key: "plan" } },
    callWS: async (msg) => {
      calls.push({ ...msg });
      return {
        classes: ["05a", "09b"], plan_updated: null,
        days: [{ date: "2099-12-14", day_label: "14.12.2099 Montag", info: [], entries }],
      };
    },
  };
  if (classSensor) {
    hass.states[CLASS] = { state: state(entries.length), attributes: attrs({ class_name: "06B" }) };
    hass.entities[CLASS] = { platform: "dsb_vertretungsplan", translation_key: "class_plan" };
  }
  return hass;
}

async function render(config, hass) {
  const card = new Card();
  card.setConfig(config);
  card.hass = hass;
  await new Promise((resolve) => setImmediate(resolve));
  return card;
}
const fields = (editor) => Array.from(editor.child.schema, (f) => f.name);

test("card version equals the integration version", () => {
  assert.match(SOURCE, new RegExp(`CARD_VERSION = "${MANIFEST.version}"`));
});

test("a class sensor brings its class along", async () => {
  const hass = makeHass();
  const card = await render({ entity: CLASS }, hass);
  assert.equal(hass.calls[0].class_name, "06B");
  assert.equal(hass.calls[0].entity_id, CLASS);
  assert.match(card.shadowRoot.innerHTML, /Klasse 06B/);
  // no typo hint for a class without substitutions
  assert.doesNotMatch(card.shadowRoot.innerHTML, /Klassen im Plan/);
});

test("the class sensor wins over a left-over class option", async () => {
  const hass = makeHass();
  await render({ entity: CLASS, class: "09b" }, hass);
  assert.equal(hass.calls[0].class_name, "06B");
});

test("existing cards: school-wide sensor with and without a class", async () => {
  const entries = [{ type: "Entfall", classes: "05a", lesson: "1", subject: "Ma", changes: {} }];
  const hass = makeHass({ entries });
  let card = await render({ entity: PLAN, class: "05a" }, hass);
  assert.equal(hass.calls[0].class_name, "05a");
  assert.match(card.shadowRoot.innerHTML, /Klasse 05a/);
  card = await render({ entity: PLAN }, hass);
  assert.equal(hass.calls[1].class_name, "");
  assert.match(card.shadowRoot.innerHTML, /account-group-outline/); // shows the class per row
  card = await render({ entity: PLAN, class: "07x" }, makeHass());
  assert.match(card.shadowRoot.innerHTML, /Klassen im Plan: 05a, 09b/); // typo hint stays
});

test("the title keeps the class while the sensor is unavailable", async () => {
  const card = await render({ entity: CLASS }, makeHass());
  card.hass = makeHass({ unavailable: true });
  assert.match(card.shadowRoot.innerHTML, /Klasse 06B/);
  assert.match(card.shadowRoot.innerHTML, /nicht erreichbar/);
});

test("switching the entity in the editor preview does not keep the old class", async () => {
  const hass = makeHass();
  const card = await render({ entity: CLASS }, hass);
  card.setConfig({ entity: PLAN });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(hass.calls.at(-1).entity_id, PLAN);
  assert.equal(hass.calls.at(-1).class_name, "");
});

test("a new card suggests a class sensor if there is one", () => {
  assert.equal(Card.getStubConfig(makeHass()).entity, CLASS);
  assert.equal(Card.getStubConfig(makeHass({ classSensor: false })).entity, PLAN);
  assert.equal(Card.getStubConfig(undefined).entity, "");
});

test("the editor asks for the class only with the school-wide sensor", () => {
  const editor = new Editor();
  editor.setConfig({ entity: PLAN, class: "05a" });
  editor.hass = makeHass();
  assert.ok(fields(editor).includes("class"));
  editor.child["value-changed"]({ stopPropagation() {}, detail: { value: { entity: CLASS, class: "05a" } } });
  assert.deepEqual({ ...editor.events[0].detail.config }, { entity: CLASS });
  editor.setConfig(editor.events[0].detail.config);
  assert.ok(!fields(editor).includes("class"));
  editor.hass = makeHass({ unavailable: true }); // still known from the registry
  assert.ok(!fields(editor).includes("class"));
});
