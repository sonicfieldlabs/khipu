import React from "react";
import assert from "node:assert/strict";
import { test } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { JSDOM } from "jsdom";
import { Inspected, Inspector, SelectRow } from "../web/src/Inspector";
import { ConfirmDialog } from "../web/src/ConfirmDialog";
import { MonitorDisclosure } from "../web/src/MonitorDisclosure";

Object.assign(globalThis, { React });
const dom = (html: string) => new JSDOM(html).window.document;

test("the inspector is a labelled complementary column with its own close control", () => {
  const doc = dom(
    renderToStaticMarkup(
      <Inspected
        inspector={
          <Inspector
            selection="run:a"
            title="A run"
            meta="run:a"
            onClose={() => {}}
          >
            <p>Detail</p>
          </Inspector>
        }
      >
        <p>Table</p>
      </Inspected>,
    ),
  );
  const aside = doc.querySelector("aside.inspector")!;
  const heading = doc.getElementById(aside.getAttribute("aria-labelledby")!)!;
  assert.equal(heading.textContent, "A run");
  assert.equal(heading.getAttribute("tabindex"), "-1");
  assert.ok(doc.querySelector('[aria-label="Close the inspector"]'));
  assert.equal(
    doc.querySelector(".inspected")!.getAttribute("data-open"),
    "true",
  );
});

test("without a selection there is no inspector column", () => {
  const doc = dom(
    renderToStaticMarkup(
      <Inspected inspector={null}>
        <p>Table</p>
      </Inspected>,
    ),
  );
  assert.equal(
    doc.querySelector(".inspected")!.getAttribute("data-open"),
    null,
  );
  assert.equal(doc.querySelector(".inspector"), null);
});

test("a row is selected by a button a keyboard reaches, and says whether it is selected", () => {
  const doc = dom(
    renderToStaticMarkup(
      <SelectRow selected onSelect={() => {}}>
        Testing
      </SelectRow>,
    ),
  );
  const button = doc.querySelector("button")!;
  assert.equal(button.getAttribute("type"), "button");
  assert.equal(button.getAttribute("aria-pressed"), "true");
});

test("a destructive confirmation offers Cancel first and names the action on a danger button", () => {
  const doc = dom(
    renderToStaticMarkup(
      <ConfirmDialog
        title="Restart Khipu?"
        confirm="Restart Khipu"
        onConfirm={() => {}}
        onCancel={() => {}}
      >
        <p>2 active runs will stop.</p>
      </ConfirmDialog>,
    ),
  );
  const buttons = [...doc.querySelectorAll("button")];
  assert.deepEqual(
    buttons.map((b) => b.textContent),
    ["Cancel", "Restart Khipu"],
  );
  assert.ok(buttons[0].hasAttribute("autofocus"));
  assert.ok(buttons[1].classList.contains("danger"));
  assert.match(doc.body.textContent!, /2 active runs will stop/);
});

test("a partial Monitor is a caution band, never the failure style", () => {
  const html = renderToStaticMarkup(
    <MonitorDisclosure
      value={{
        state: "partial",
        unavailable_sections: [],
        withheld: { decisions: 14, paths: 14 },
        reason: "Oída withholds 14 retained routing decisions.",
      }}
    />,
  );
  assert.match(html, /class="caution-band"/);
  assert.doesNotMatch(html, /failure-band|role="alert"/);
});
