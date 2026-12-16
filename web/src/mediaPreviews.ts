/** Keep native previews independent from the Station mixer and microphone capture.
 * Changing pages releases hidden clips. Switching clips preserves one recent seek. */
export function managePreviews(doc: Document, allowed: () => boolean) {
  const recent = new Set<HTMLAudioElement>();
  const win = doc.defaultView!;
  const release = (audio: HTMLAudioElement) => {
    recent.delete(audio);
    audio.pause();
    // Restore the declarative URL with preload=none, releasing decoder and buffers.
    // Blob URLs still belong to the component that created them.
    const src = audio.getAttribute("src");
    if (src && !audio.srcObject) {
      audio.preload = "none";
      audio.removeAttribute("src");
      audio.load();
      audio.setAttribute("src", src);
    }
  };
  const sweep = () => {
    for (const audio of recent)
      if (!audio.isConnected || audio.closest("[hidden]")) release(audio);
    if (!recent.size) observer.disconnect();
  };
  const observer = new win.MutationObserver(sweep);
  const clear = () => {
    for (const audio of recent) release(audio);
    observer.disconnect();
  };
  const play = (event: Event) => {
    const audio = event.target;
    if (!(audio instanceof win.HTMLAudioElement) || !audio.controls) return;
    if (!allowed() || audio.closest("[hidden]")) {
      audio.pause();
      if (!allowed()) win.dispatchEvent(new win.Event("khipu-playback-locked"));
      return;
    }
    for (const other of recent)
      if (other !== audio && !other.paused) other.pause();
    if (!recent.size)
      observer.observe(doc.documentElement, {
        subtree: true,
        childList: true,
        attributes: true,
        attributeFilter: ["hidden"],
      });
    recent.delete(audio);
    recent.add(audio);
    while (recent.size > 2) release(recent.values().next().value!);
  };
  const permission = () => {
    if (!allowed()) clear();
  };
  doc.addEventListener("play", play, true);
  win.addEventListener("pagehide", clear);
  win.addEventListener("khipu-playback-change", permission);
  win.addEventListener("khipu-workspace-change", clear);
  return () => {
    clear();
    doc.removeEventListener("play", play, true);
    win.removeEventListener("pagehide", clear);
    win.removeEventListener("khipu-playback-change", permission);
    win.removeEventListener("khipu-workspace-change", clear);
  };
}
