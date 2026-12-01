// Khipu Remote's recorder: hands the samples to the page, untouched, with their peak.
// Served from Khipu's own origin, because the page's policy admits no script made in the page.
// Blocks of 128 frames are gathered into batches of 2048 (about 43 ms at 48 kHz), so the page
// receives some twenty messages a second rather than four hundred. On "stop" what is gathered is
// sent before the processor ends.
const BATCH = 2048;

class KhipuRecorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.recording = true;
    this.buffers = null;
    this.filled = 0;
    this.peak = 0;
    this.port.onmessage = (event) => {
      if (event.data === "stop") this.recording = false;
    };
  }

  flush() {
    if (!this.buffers || !this.filled) return;
    const channels = this.buffers.map((buffer) => buffer.slice(0, this.filled));
    this.port.postMessage(
      { channels, peak: this.peak },
      channels.map((channel) => channel.buffer),
    );
    this.filled = 0;
    this.peak = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!this.recording) {
      this.flush();
      this.port.postMessage({ done: true });
      return false;
    }
    if (input && input.length) {
      if (!this.buffers || this.buffers.length !== input.length)
        this.buffers = input.map(() => new Float32Array(BATCH));
      const frames = input[0].length;
      let at = 0;
      while (at < frames) {
        const take = Math.min(frames - at, BATCH - this.filled);
        for (let c = 0; c < input.length; c++) {
          const channel = input[c];
          const target = this.buffers[c];
          for (let i = 0; i < take; i++) {
            const value = channel[at + i];
            target[this.filled + i] = value;
            const level = value < 0 ? -value : value;
            if (level > this.peak) this.peak = level;
          }
        }
        this.filled += take;
        at += take;
        if (this.filled === BATCH) this.flush();
      }
    }
    return true;
  }
}

registerProcessor("khipu-recorder", KhipuRecorder);
