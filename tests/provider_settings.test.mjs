// Behavioural tests for providerSettings (src/app/translation-service.js):
// pure validation over raw form values. Regression guard for the
// extraction that left it reading the DOM through an undefined `$`,
// which broke submit, summary translation, and provider check alike
// while every node test stayed green.
import { strict as assert } from "node:assert";
import test from "node:test";
import { providerSettings } from "../src/app/translation-service.js";

const fields = {
  apiKey: "k", baseUrl: "https://api.openai.com/v1", model: "gpt-6-luna",
  timeout: "60", maxRequests: "200", rpm: "60", tpm: "",
  parallel: "4", maxPrompt: "100000", maxCompletion: "10000",
  maxOutput: "4096", reasoning: true,
  inputPrice: "", outputPrice: "", maxCost: "",
};

test("valid form values produce the provider payload", () => {
  const provider = providerSettings({}, fields);
  assert.equal(provider.protocol, "openai-chat-completions");
  assert.equal(provider.base_url, "https://api.openai.com/v1");
  assert.equal(provider.api_key, "k");
  assert.equal(provider.timeout_seconds, 60);
  assert.equal(provider.max_tokens_per_minute, null);
  assert.ok(!("supports_reasoning_effort" in provider));
  assert.ok(!("max_cost_usd" in provider));
});

test("reasoning declaration is sent only when Services advertises it", () => {
  const caps = { translations: { reasoning_effort_declaration: true } };
  assert.equal(providerSettings(caps, fields).supports_reasoning_effort, true);
  assert.equal(
    providerSettings(caps, { ...fields, reasoning: false }).supports_reasoning_effort,
    false,
  );
});

test("missing key, credentialed URL, and out-of-range limits are rejected", () => {
  assert.throws(() => providerSettings({}, { ...fields, apiKey: "" }), /API Key/);
  assert.throws(
    () => providerSettings({}, { ...fields, baseUrl: "https://user:pw@api.example/v1" }),
    /不能在 URL 中放凭据/,
  );
  assert.throws(() => providerSettings({}, { ...fields, timeout: "1" }), /超出允许范围/);
  assert.throws(() => providerSettings({}, { ...fields, parallel: "99" }), /超出允许范围/);
});

test("cost cap requires both prices, then rides along", () => {
  assert.throws(
    () => providerSettings({}, { ...fields, maxCost: "5" }),
    /同时填写输入和输出/,
  );
  const provider = providerSettings({}, {
    ...fields, inputPrice: "1.5", outputPrice: "6", maxCost: "5",
  });
  assert.equal(provider.input_usd_per_million_tokens, 1.5);
  assert.equal(provider.output_usd_per_million_tokens, 6);
  assert.equal(provider.max_cost_usd, 5);
});
