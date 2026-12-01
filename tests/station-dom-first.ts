/**
 * Import before react-dom in a test that drives form inputs. React decides at module load whether
 * the `input` event is supported, and with no document at that moment it never wires range and
 * text inputs' onChange. Tests may still replace `window` and `document` afterwards.
 */
import { JSDOM } from "jsdom";

const { window } = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://station/",
});
Object.assign(globalThis, { window, document: window.document });
