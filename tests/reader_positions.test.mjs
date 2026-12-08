// Reader scroll positions (Apple Books: "place saved automatically").
// parseReaderPositions / updateReaderPositions are pure: storage.js has no
// top-level DOM access, so they can be imported directly in node.
import test from "node:test";
import assert from "node:assert/strict";
import {
  READER_POSITIONS_LIMIT,
  parseReaderPositions,
  updateReaderPositions,
} from "../src/app/storage.js";

test("parseReaderPositions: empty and malformed input yields no positions", () => {
  assert.deepEqual(parseReaderPositions(null), {});
  assert.deepEqual(parseReaderPositions(""), {});
  assert.deepEqual(parseReaderPositions("{not json"), {});
  assert.deepEqual(parseReaderPositions("[1, 2]"), {});
  assert.deepEqual(parseReaderPositions("\"text\""), {});
  assert.deepEqual(parseReaderPositions("42"), {});
});

test("parseReaderPositions: only positive finite numbers survive", () => {
  assert.deepEqual(
    parseReaderPositions(JSON.stringify({
      "neurips-2026-a": 600,
      "neurips-2026-b": 0,
      "neurips-2026-c": -5,
      "neurips-2026-d": "600",
      "neurips-2026-e": null,
      "neurips-2026-f": Number.NaN,
      "": 100,
    })),
    { "neurips-2026-a": 600 },
  );
});

test("updateReaderPositions: saving a position round-trips", () => {
  const text = updateReaderPositions("{}", "neurips-2026-a", 600);
  assert.deepEqual(parseReaderPositions(text), { "neurips-2026-a": 600 });
});

test("updateReaderPositions: scrolling back to the top deletes the entry", () => {
  const before = JSON.stringify({ "neurips-2026-a": 600, "neurips-2026-b": 300 });
  assert.deepEqual(
    parseReaderPositions(updateReaderPositions(before, "neurips-2026-a", 0)),
    { "neurips-2026-b": 300 },
  );
});

test("updateReaderPositions: re-saving moves the entry to most recent", () => {
  const before = JSON.stringify({ "neurips-2026-a": 100, "neurips-2026-b": 200 });
  const after = updateReaderPositions(before, "neurips-2026-a", 500);
  assert.deepEqual(Object.keys(parseReaderPositions(after)), ["neurips-2026-b", "neurips-2026-a"]);
  assert.equal(parseReaderPositions(after)["neurips-2026-a"], 500);
});

test("updateReaderPositions: the map is capped, oldest evicted first", () => {
  let text = "{}";
  for (let i = 0; i < READER_POSITIONS_LIMIT + 5; i++) {
    text = updateReaderPositions(text, `paper-${i}`, 100 + i);
  }
  const positions = parseReaderPositions(text);
  assert.equal(Object.keys(positions).length, READER_POSITIONS_LIMIT);
  assert.equal(positions["paper-0"], undefined);
  assert.equal(positions["paper-4"], undefined);
  assert.equal(positions["paper-5"], 105);
  assert.equal(positions[`paper-${READER_POSITIONS_LIMIT + 4}`], 100 + READER_POSITIONS_LIMIT + 4);
});

test("updateReaderPositions: malformed stored text is replaced, not merged", () => {
  const text = updateReaderPositions("{broken", "neurips-2026-a", 600);
  assert.deepEqual(parseReaderPositions(text), { "neurips-2026-a": 600 });
});
