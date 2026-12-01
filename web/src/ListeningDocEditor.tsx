import { usePageVisible } from "./useKhipuFeed";
import { usePanelActive } from "./PanelActivity";
import { useEffect, useRef, useState } from "react";
import { request } from "./api";
import { Help, StatusChip } from "./ui";
import { ConfirmDialog } from "./ConfirmDialog";
import { registerUnsavedDraft } from "./draftGuards";

export type CovenantDocument = {
  text: string;
  sha256: string;
  active: boolean;
  path?: string;
  max_characters: number;
  starter: string;
  workspace?: string | null;
  /** Oída owns the document. False when Khipu shows a read-only copy. */
  editable?: boolean;
  source?: "oida" | "workspace_mirror";
  offline_reason?: string;
};

const loadCovenant = (
  signal: AbortSignal,
  body?: { text: string; expected_sha256: string },
) =>
  request<CovenantDocument>("/api/owner/covenant", {
    method: body ? "PUT" : "GET",
    body,
    signal,
    limit: 65536,
    fallback: "Could not load LISTENING.md",
  });

export function ListeningDocEditor() {
  const pageVisible = usePageVisible();
  const visible = usePanelActive() && pageVisible;
  const [doc, setDoc] = useState<CovenantDocument | null>(null);
  const [text, setText] = useState("");
  const [action, setAction] = useState<"load" | "save" | null>(null);
  const busy = action !== null;
  const pending = useRef<AbortController | null>(null);
  const [discarding, setDiscarding] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function fetchDocument() {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setAction("load");
    setError("");
    setNotice("");
    try {
      const v = await loadCovenant(controller.signal);
      if (controller.signal.aborted) return null;
      setDoc(v);
      setText(v.text);
      setError("");
      return v;
    } catch (e) {
      if (!controller.signal.aborted) setError((e as Error).message);
      return null;
    } finally {
      if (!controller.signal.aborted) setAction(null);
    }
  }

  useEffect(() => {
    const changed = () => {
      pending.current?.abort();
      setDoc(null);
      setText("");
      setAction(null);
      setDiscarding(false);
      setNotice("");
      setError(
        "The workspace changed. Reopen LISTENING.md in the current workspace.",
      );
    };
    window.addEventListener("khipu-workspace-change", changed);
    return () => {
      pending.current?.abort();
      window.removeEventListener("khipu-workspace-change", changed);
    };
  }, []);

  useEffect(() => {
    if (!visible) {
      if (action === "load") setAction(null);
      return;
    }
    if (doc) return;
    void fetchDocument();
    const initial = pending.current;
    return () => {
      if (pending.current === initial) initial?.abort();
    };
  }, [visible]);

  async function handleSave() {
    if (!doc) return;
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setAction("save");
    setError("");
    setNotice("");
    try {
      const v = await loadCovenant(controller.signal, {
        text,
        expected_sha256: doc.sha256,
      });
      if (controller.signal.aborted) return;
      setDoc(v);
      setText(v.text);
      setNotice(
        "LISTENING.md saved to active workspace. New listenings use this revision.",
      );
    } catch (e) {
      if (!controller.signal.aborted) setError((e as Error).message);
    } finally {
      if (!controller.signal.aborted) setAction(null);
    }
  }

  const isDirty = doc !== null && text !== doc.text;
  useEffect(() => {
    if (isDirty) return registerUnsavedDraft("LISTENING.md");
  }, [isDirty, text]);
  const reload = async () => {
    setDiscarding(false);
    const current = await fetchDocument();
    if (current)
      setNotice(
        current.source === "workspace_mirror" || current.editable === false
          ? "Loaded the read-only workspace mirror. Oída is unavailable."
          : "Reloaded the current revision from Oída.",
      );
  };
  const maxChars = doc?.max_characters ?? 4000;
  // Oída is the only writer. When it is unreachable Khipu shows the
  // workspace copy and refuses edits rather than writing the file itself.
  const readOnly = doc?.editable === false;

  return (
    <div
      className="listening-doc-page"
      aria-label="LISTENING.md Workspace Editor"
    >
      <div className="listening-doc-header">
        <div>
          <p className="listening-doc-subtitle">
            Core listening orientation and perceptual covenant for this
            workspace. Directs model attention, auditory vocabulary, and
            interpretive bounds.
          </p>
        </div>
        <div className="listening-doc-badges">
          <StatusChip active={!readOnly && !!doc?.active}>
            {!doc
              ? busy
                ? "Loading…"
                : "Revision unavailable"
              : readOnly
                ? "Oída offline · read-only"
                : doc.active
                  ? "Orientation active"
                  : "Empty orientation"}
          </StatusChip>
          {doc?.workspace && (
            <span className="source-chip mono">Workspace: {doc.workspace}</span>
          )}
          {isDirty ? (
            <span className="source-chip source-warn">Unsaved changes</span>
          ) : (
            <span className="source-chip">Current revision</span>
          )}
        </div>
      </div>

      <div className="listening-doc-editor-container">
        <div className="listening-doc-bar">
          <label
            htmlFor="listening-md-textarea"
            className="listening-doc-label"
          >
            LISTENING.md · this workspace's copy, held by Oída
          </label>
          <span className="source-detail mono">
            {text.length} / {maxChars} characters
          </span>
        </div>

        <textarea
          id="listening-md-textarea"
          className="listening-doc-textarea"
          rows={18}
          maxLength={maxChars}
          value={text}
          readOnly={!doc || readOnly}
          disabled={busy}
          placeholder="# Listening&#10;&#10;Enter listening orientation principles..."
          onChange={(e) => {
            setText(e.target.value);
            setNotice("");
          }}
          spellCheck={false}
        />

        <div className="listening-doc-actions">
          <button
            className="action-primary"
            disabled={busy || !doc || readOnly}
            onClick={handleSave}
          >
            {action === "save" ? "Saving…" : "Save LISTENING.md"}
          </button>
          <button
            disabled={busy || !doc || readOnly}
            onClick={() => {
              if (doc?.starter) {
                setText(doc.starter);
                setNotice(
                  "Loaded Khipu's packaged listening identity. Review it and click Save; Oída writes the file.",
                );
              }
            }}
          >
            Use Khipu's default
          </button>
          <button
            disabled={busy}
            onClick={() => (isDirty ? setDiscarding(true) : void reload())}
          >
            Reload from Disk
          </button>
        </div>
      </div>

      {discarding && (
        <ConfirmDialog
          title="Reload LISTENING.md?"
          confirm="Discard changes and reload"
          onCancel={() => setDiscarding(false)}
          onConfirm={() => void reload()}
        >
          <p>
            Your unsaved LISTENING.md changes will be replaced by the current
            owner revision. A failed read keeps your draft.
          </p>
        </ConfirmDialog>
      )}

      {readOnly && doc?.offline_reason && (
        <p role="status" className="notice-banner">
          {doc.offline_reason}. Oída owns this document, so Khipu does not edit
          it while the owner is unavailable.
        </p>
      )}
      {notice && (
        <p role="status" className="notice-banner">
          {notice}
        </p>
      )}
      {error && (
        <p role="alert" className="error-banner">
          {error}
        </p>
      )}

      <div className="listening-doc-info">
        <Help summary="About LISTENING.md & Perceptual Sovereignty">
          <p>
            <strong>LISTENING.md</strong> shapes how neural listening models
            (such as MOSS-Audio and cloud reasoners) attend to and articulate
            what they hear. It acts as an operator-authored orientation, guiding
            descriptive rigor, uncertainty disclosure, musical nuance, and
            contextual continuity.
          </p>
          <p>
            Oída owns the document and stores it in the active workspace, so
            each workspace keeps its own revision and the digest travels with
            the passes that used it. Khipu edits it through Oída and never
            writes the file itself. Khipu ships a default identity, offered
            above as a starting revision; a workspace that already has one is
            left alone.
          </p>
          {doc?.path && (
            <p className="source-detail mono">
              Canonical path: {doc.path} · SHA-256: {doc.sha256}
            </p>
          )}
        </Help>
      </div>
    </div>
  );
}
