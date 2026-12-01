import { test } from "node:test";
import assert from "node:assert/strict";
import {
  initial,
  listeningModelPatch,
  normalizeSourceModel,
} from "../web/src/khipuSettings.ts";

test("audio deployment selection clears the legacy model id", () => {
  const audio_model = {
    provider_id: "huggingface",
    model_id: "MOSS-Audio-4B-Instruct",
    deployment_id: "moss-instruct",
  };
  assert.deepEqual(listeningModelPatch({ id: "catalogue-id", audio_model }), {
    model_id: null,
    audio_model,
  });
  assert.deepEqual(listeningModelPatch({ id: "instruct" }), {
    model_id: "instruct",
    audio_model: null,
  });
  assert.deepEqual(
    listeningModelPatch({
      id: "instruct",
      audio_model: { ...audio_model, model_id: "instruct" },
    }),
    { model_id: "instruct", audio_model: null },
  );
});

test("migrated source state cannot retain both model selectors", () => {
  const audio_model = {
    provider_id: "huggingface",
    model_id: "MOSS-Audio-4B-Instruct",
    deployment_id: "moss-instruct",
  };
  assert.deepEqual(
    normalizeSourceModel({
      ...initial.source,
      model_id: "instruct",
      audio_model,
    }),
    { ...initial.source, model_id: null, audio_model },
  );
});
