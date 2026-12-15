const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { resolve } = require("node:path");
const test = require("node:test");
const { runInNewContext, Script } = require("node:vm");

const html = readFileSync(resolve(__dirname, "../src/widget/catdesk_dashboard.html"), "utf8");
const start = html.indexOf("        function connectMcpApp() {");
const end = html.indexOf("        renderLoading(INITIAL_TOOL_NAME);", start);
assert.ok(start >= 0 && end > start);
const bridge = html.slice(start, end);
const key = "widgetPayload";
const origin = "https://example.test";
const resultPayload = (value) => ({ [key]: value });

function harness(initialLegacy) {
  const payloads = [];
  const messages = [];
  const events = new Map();
  const parent = { postMessage: (message, destination) => messages.push({ message, destination }) };
  const window = {
    parent,
    openai: initialLegacy && { toolResponseMetadata: initialLegacy },
    addEventListener: (name, callback) => events.set(name, callback),
  };
  runInNewContext(bridge + "\nconnectMcpApp();", {
    window,
    isPlainObject: (value) => !!value && typeof value === "object" && !Array.isArray(value),
    hasPureMetaPayload: (value) => typeof value?.[key] === "string",
    applyPayload: (value) => payloads.push(value[key]),
  });
  const dispatch = (value, eventOrigin = origin, source = parent) => {
    events.get("message")({ data: value, origin: eventOrigin, source });
  };
  const handshake = () => {
    const init = messages[0].message;
    dispatch({ jsonrpc: "2.0", id: init.id, result: { protocolVersion: init.params.protocolVersion } });
  };
  const standard = (value, eventOrigin, source) => dispatch({
    jsonrpc: "2.0", method: "ui/notifications/tool-result", params: { _meta: resultPayload(value) },
  }, eventOrigin, source);
  return { window, messages, events, payloads, handshake, standard, dispatch };
}

test("widget scripts parse", () => {
  for (const [, source] of html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/gi)) {
    if (source.trim()) new Script(source);
  }
});

test("standard handshake binds widget events to the trusted parent", () => {
  const h = harness();
  assert.equal(h.messages[0].message.method, "ui/initialize");
  h.standard("before handshake");
  h.handshake();
  assert.equal(h.messages[1].message.method, "ui/notifications/initialized");
  assert.equal(h.messages[1].destination, origin);
  h.standard("not parent", origin, {});
  h.standard("other origin", "https://other.example.test");
  h.standard("standard metadata");
  assert.deepEqual(h.payloads, ["standard metadata"]);
});

test("legacy injected result works without a standard handshake", () => {
  const h = harness(resultPayload("initial legacy"));
  assert.deepEqual(h.payloads, ["initial legacy"]);
  h.window.openai.toolResponseMetadata = resultPayload("later legacy");
  h.events.get("openai:set_globals")({ detail: {} });
  assert.deepEqual(h.payloads, ["initial legacy", "later legacy"]);
});

test("legacy injected result cannot override a standard result", () => {
  const h = harness();
  h.handshake();
  h.standard("standard metadata");
  h.window.openai = { toolResponseMetadata: resultPayload("legacy after standard") };
  h.events.get("openai:set_globals")({ detail: {} });
  assert.deepEqual(h.payloads, ["standard metadata"]);
});
