import { projection, readBounded } from "./bundle";
import "./artifact.css";
const root = document.getElementById("artifact")!;
async function read(path: string) {
  return readBounded(await fetch(path, { cache: "no-store" }), 4 * 1024 * 1024);
}
const parse = (v: Uint8Array) => JSON.parse(new TextDecoder().decode(v));
async function start() {
  const manifest = parse(await read("manifest.json"));
  if (
    manifest.contract !== "centaur/observatory-export/v1" ||
    manifest.file !== "observatory.json" ||
    !Number.isFinite(Date.parse(manifest.expires_at)) ||
    Date.parse(manifest.expires_at) <= Date.now()
  )
    throw Error(
      "Artifact expired or manifest invalid. Rebuild from current approved projections.",
    );
  const bytes = await read(manifest.file);
  const digest = Array.from(
    new Uint8Array(
      await crypto.subtle.digest("SHA-256", new Uint8Array(bytes)),
    ),
  )
    .map((v) => v.toString(16).padStart(2, "0"))
    .join("");
  if (digest !== manifest.sha256) throw Error("Artifact hash mismatch");
  const data = parse(bytes);
  if (
    data.contract !== "centaur/observatory-projection/v1" ||
    !Array.isArray(data.records) ||
    data.records.length > 1000 ||
    !Array.isArray(data.edges) ||
    data.edges.length ||
    Object.keys(data).some(
      (k) => !["contract", "records", "edges", "spectral"].includes(k),
    ) ||
    !Array.isArray(data.spectral) ||
    data.spectral.length
  )
    throw Error("Unsupported artifact fields or graph");
  const records = data.records.map(projection);
  let offset = 0;
  const draw = () => {
    root.replaceChildren();
    const heading = document.createElement("h1");
    heading.textContent = "Approved Observatory / History";
    root.append(heading);
    const note = document.createElement("p");
    note.textContent = `Approved metadata only · expires ${manifest.expires_at}. Spectral publication is unavailable under the current grant contract. Downloaded copies cannot be recalled.`;
    root.append(note);
    const table = document.createElement("table");
    const caption = document.createElement("caption");
    caption.textContent = `${records.length} approved records · ${offset + 1}–${Math.min(records.length, offset + 25)}`;
    table.append(caption);
    for (const record of records.slice(offset, offset + 25)) {
      const row = document.createElement("tr"),
        cell = document.createElement("td"),
        details = document.createElement("details"),
        summary = document.createElement("summary"),
        pre = document.createElement("pre");
      summary.textContent = record.summary || record.akousma_id;
      pre.textContent = JSON.stringify(record, null, 2);
      details.append(summary, pre);
      cell.append(details);
      row.append(cell);
      table.append(row);
    }
    root.append(table);
    for (const [name, delta] of [
      ["Previous", -25],
      ["Next", 25],
    ] as const) {
      const b = document.createElement("button");
      b.textContent = name;
      b.disabled = delta < 0 ? offset === 0 : offset + 25 >= records.length;
      b.onclick = () => {
        offset += delta;
        draw();
      };
      root.append(b);
    }
  };
  draw();
  const expire = () => {
    if (Date.parse(manifest.expires_at) <= Date.now()) {
      root.textContent =
        "This artifact has expired. Obtain a rebuilt approved projection.";
      clearInterval(timer);
    }
  };
  const timer = setInterval(expire, 1000);
  document.addEventListener("visibilitychange", expire);
}
void start().catch((e) => {
  root.textContent = e.message;
});
