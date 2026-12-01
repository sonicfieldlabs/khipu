import assert from "node:assert/strict";
import test from "node:test";
import { choiceName, sourceChoices } from "../web/src/sourceChoices.ts";
import {
  clampDuration,
  maximumDuration,
  minimumDuration,
} from "../web/src/khipuSettings.ts";

const parts = {
  radios: [{ id: "fip", name: "FIP" }],
  signals: [{ id: "solar", label: "Solar wind speed" }],
  devices: [{ id: "0", label: "Mac interface" }],
  library: [{ key: "a".repeat(64), title: "Rain" }],
};

test("cosmic signals expose their label as the option name", () => {
  assert.deepEqual(sourceChoices("cosmic", parts), [
    { id: "solar", name: "Solar wind speed" },
  ]);
  assert.equal(
    choiceName(sourceChoices("cosmic", parts), "solar"),
    "Solar wind speed",
  );
  assert.equal(
    choiceName(sourceChoices("cosmic", parts), "missing"),
    "missing",
  );
});

test("every source family normalises to id and name", () => {
  assert.deepEqual(sourceChoices("radio", parts), [{ id: "fip", name: "FIP" }]);
  assert.deepEqual(sourceChoices("microphone", parts), [
    { id: "0", name: "Mac interface" },
  ]);
  assert.deepEqual(sourceChoices("library", parts), [
    { id: "a".repeat(64), name: "Rain" },
  ]);
  assert.deepEqual(sourceChoices("file", parts), []);
});

test("duration ranges agree with the backend bounds", () => {
  assert.equal(maximumDuration("medium"), 380);
  assert.equal(maximumDuration("ace-turbo"), 30);
  assert.equal(maximumDuration("sm-sfx"), 120);
  assert.equal(minimumDuration("ace-turbo"), 10);
  assert.equal(minimumDuration("sm-sfx"), 1);
  assert.equal(maximumDuration("sm-sfx", { max_duration: 47 }), 47);
  assert.equal(clampDuration("sm-sfx", 0.2), 1);
  assert.equal(clampDuration("sm-sfx", 0.2, { min_duration: 0.1 }), 0.2);
  assert.equal(clampDuration("ace-turbo", 200), 30);
});

test("simulated selection excludes ordinary library sounds", () => {
  assert.deepEqual(
    sourceChoices("simulated", {
      ...parts,
      library: [
        ...parts.library,
        {
          key: "design",
          title: "Seeded partials",
          generation_receipt: {
            simulated: { contract: "germ/simulated-source/v1" },
          },
        },
      ],
    }),
    [{ id: "design", name: "Seeded partials" }],
  );
});
