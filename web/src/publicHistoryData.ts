import { projection, type Projection } from "./bundle.ts";

export type PublicSnapshot = {
  epoch: string;
  offset: number;
  high_water_offset: number;
  has_more: boolean;
  records: Projection[];
};

export function publicSnapshot(value: any): PublicSnapshot {
  if (
    !value ||
    value.contract !== "listeningstackweb/public-journal/v1" ||
    value.audience !== "public" ||
    value.kind !== "snapshot" ||
    typeof value.epoch !== "string" ||
    !value.epoch ||
    value.epoch.length > 128 ||
    !Number.isSafeInteger(value.offset) ||
    value.offset < 0 ||
    !Number.isSafeInteger(value.high_water_offset) ||
    value.high_water_offset < value.offset ||
    typeof value.has_more !== "boolean" ||
    !Array.isArray(value.entries) ||
    value.entries.length > 25
  )
    throw Error("Unsupported public History snapshot");
  return {
    epoch: value.epoch,
    offset: value.offset,
    high_water_offset: value.high_water_offset,
    has_more: value.has_more,
    records: value.entries.map((entry: any) => projection(entry?.record)),
  };
}
