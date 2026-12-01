import type { Source } from "./khipuSettings";

export type Choice = { id: string; name: string };
type Station = { id: string; name: string };
type Signal = { id: string; label: string };
type Device = { id: string; label: string };
type LibrarySound = {
  key: string;
  title: string;
  generation_receipt?: unknown;
};

/**
 * Normalises every source family to `{ id, name }` so one `<select>` can render
 * radios (`name`), cosmic signals (`label`), Mac inputs (`label`) and Library
 * sounds (`key`/`title`) without per-kind branching in the view.
 */
export function sourceChoices(
  kind: Source["kind"],
  parts: {
    radios: Station[];
    signals: Signal[];
    devices: Device[];
    library: LibrarySound[];
    soundLabel?: (sound: LibrarySound) => string;
  },
): Choice[] {
  switch (kind) {
    case "radio":
      return parts.radios.map((s) => ({ id: s.id, name: s.name }));
    case "cosmic":
      return parts.signals.map((s) => ({ id: s.id, name: s.label }));
    case "microphone":
      return parts.devices.map((d) => ({ id: d.id, name: d.label }));
    case "simulated":
      return parts.library
        .filter(
          (s) =>
            s.generation_receipt &&
            typeof s.generation_receipt === "object" &&
            "simulated" in s.generation_receipt,
        )
        .map((s) => ({ id: s.key, name: s.title }));
    case "library":
      return parts.library.map((s) => ({
        id: s.key,
        name: parts.soundLabel ? parts.soundLabel(s) : s.title,
      }));
    default:
      return [];
  }
}

export function choiceName(choices: Choice[], id: string) {
  return choices.find((c) => c.id === id)?.name ?? id;
}
