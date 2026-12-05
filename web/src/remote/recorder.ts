import {
  ARRIVAL_BYTES,
  type DeclaredSheet,
  type MicrophoneTreatment,
} from "../arrivals";

/** What a take is recorded as: uncompressed WAV by default, AAC for long takes. */
export type TakeFormat = "wav" | "aac";

/** The microphone treatment as the sheet names it (`khipu/arrival/v1`, `microphone`). */
export type Treatment = MicrophoneTreatment;

export type Take = {
  /** The key the take is kept and sent under, chosen when it began. */
  key?: string;
  blob: Blob;
  name: string;
  format: TakeFormat;
  seconds: number;
  started_at: string;
  /** The rate and channels of the file, when they are known. A WAV take is encoded here, so
   * they are. A compressed take is encoded by the browser from the microphone's own track:
   * they are what that track reported, and absent when it reported none. */
  sample_rate?: number;
  channels?: number;
  requested: Treatment;
  granted: Treatment;
  /** Why the take ended before it was stopped, when it did. */
  cut: string | null;
  /** Where it was heard, only when the operator attached it to this take. */
  location?: TakeLocation;
};

/** The akousma `location` block, as the phone reports it when the take begins. */
export type TakeLocation = {
  lat: number;
  lon: number;
  accuracy_m?: number;
  altitude_m?: number;
  captured_at: string;
};

/**
 * The phone's position, asked for one take at the operator's request. Refused or unavailable
 * is an error the page says; it is never guessed.
 */
export function placeNow(timeout = 10000): Promise<TakeLocation> {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) {
      reject(new Error("This browser gives the page no position"));
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (position) => {
        const c = position.coords;
        resolve({
          lat: Math.round(c.latitude * 1e6) / 1e6,
          lon: Math.round(c.longitude * 1e6) / 1e6,
          ...(Number.isFinite(c.accuracy)
            ? { accuracy_m: Math.round(c.accuracy) }
            : {}),
          ...(c.altitude !== null && Number.isFinite(c.altitude)
            ? { altitude_m: Math.round(c.altitude) }
            : {}),
          captured_at: new Date(position.timestamp || Date.now()).toISOString(),
        });
      },
      (error) =>
        reject(
          new Error(
            error.code === error.PERMISSION_DENIED
              ? "The position was not allowed for this page"
              : "The phone could not say where it is",
          ),
        ),
      { enableHighAccuracy: true, timeout, maximumAge: 0 },
    );
  });
}

export const SAMPLE_RATE = 48000;

/** The aperture asked for: no echo cancellation, no noise suppression, no automatic gain. */
export function requestedTreatment(channels: 1 | 2): Treatment {
  return {
    echo_cancellation: false,
    noise_suppression: false,
    auto_gain_control: false,
    sample_rate: SAMPLE_RATE,
    channel_count: channels,
  };
}

/** What the system granted, read from the track itself rather than assumed from the request. */
export function grantedTreatment(settings: MediaTrackSettings): Treatment {
  const granted: Treatment = {};
  if (typeof settings.echoCancellation === "boolean")
    granted.echo_cancellation = settings.echoCancellation;
  if (typeof settings.noiseSuppression === "boolean")
    granted.noise_suppression = settings.noiseSuppression;
  if (typeof settings.autoGainControl === "boolean")
    granted.auto_gain_control = settings.autoGainControl;
  if (typeof settings.sampleRate === "number" && settings.sampleRate > 0)
    granted.sample_rate = Math.round(settings.sampleRate);
  if (typeof settings.channelCount === "number" && settings.channelCount > 0)
    granted.channel_count = Math.round(settings.channelCount);
  return granted;
}

/** Bytes a WAV take holds per second, so the recorder stops before an arrival's bound. */
export const wavBytesPerSecond = (rate: number, channels: number) =>
  rate * channels * 2;

/** The longest take that still fits one arrival, with room for the header. */
export function longestSeconds(rate: number, channels: number): number {
  return Math.floor((ARRIVAL_BYTES - 1024) / wavBytesPerSecond(rate, channels));
}

/** The 44-byte header of a 16-bit PCM WAV holding `data` bytes of samples. */
export function wavHeader(data: number, rate: number, channels: number) {
  const buffer = new ArrayBuffer(44);
  const view = new DataView(buffer);
  const ascii = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i++)
      view.setUint8(offset + i, text.charCodeAt(i));
  };
  ascii(0, "RIFF");
  view.setUint32(4, 36 + data, true);
  ascii(8, "WAVE");
  ascii(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, channels, true);
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * channels * 2, true);
  view.setUint16(32, channels * 2, true);
  view.setUint16(34, 16, true);
  ascii(36, "data");
  view.setUint32(40, data, true);
  return buffer;
}

/** A WAV made of samples already written as 16-bit parts, in order. */
export function assembleWav(parts: Blob[], rate: number, channels: number) {
  const data = parts.reduce((sum, part) => sum + part.size, 0);
  return new Blob([wavHeader(data, rate, channels), ...parts], {
    type: "audio/wav",
  });
}

/**
 * Samples written as they come: each batch is clamped, interleaved and turned into 16-bit at
 * once, into a buffer of a few seconds that becomes a part when it is full. So a take lives in
 * memory at about the size of its file, never as 32-bit blocks to be copied again at the end,
 * and every part can be kept on the phone while the take goes on.
 */
export class PcmWriter {
  readonly parts: Blob[] = [];
  frames = 0;
  private buffer: Int16Array;
  private filled = 0;

  constructor(
    readonly channels: number,
    readonly rate: number,
    private readonly onPart: (part: Blob, index: number) => void = () => {},
    partSeconds = 10,
  ) {
    this.buffer = new Int16Array(Math.max(1, rate * partSeconds) * channels);
  }

  /** One batch of samples, a block per channel (a missing channel repeats the last). */
  push(received: Float32Array[]) {
    if (!received.length) return;
    const frames = received[0].length;
    for (let frame = 0; frame < frames; frame++) {
      for (let c = 0; c < this.channels; c++) {
        const block = received[Math.min(c, received.length - 1)];
        const sample = Math.max(-1, Math.min(1, block[frame] ?? 0));
        this.buffer[this.filled++] =
          sample < 0 ? sample * 0x8000 : sample * 0x7fff;
      }
      if (this.filled === this.buffer.length) this.cut();
    }
    this.frames += frames;
  }

  private cut() {
    if (!this.filled) return;
    const part = new Blob([this.buffer.slice(0, this.filled)]);
    this.parts.push(part);
    this.filled = 0;
    this.onPart(part, this.parts.length - 1);
  }

  /** The finished WAV. What is still in the buffer becomes the last part. */
  finish(): Blob {
    this.cut();
    return assembleWav(this.parts, this.rate, this.channels);
  }
}

/** 16-bit PCM WAV of the given channels (each a list of blocks), interleaved. */
export function encodeWav(channels: Float32Array[][], rate: number): Blob {
  const writer = new PcmWriter(channels.length, rate);
  const blocks = channels[0]?.length ?? 0;
  for (let i = 0; i < blocks; i++) writer.push(channels.map((list) => list[i]));
  return writer.finish();
}

/** The AAC container this browser records, if any: MP4 on Safari, WebM/Opus elsewhere. */
export function compressedType(): string | null {
  if (typeof MediaRecorder === "undefined") return null;
  for (const type of [
    "audio/mp4;codecs=mp4a.40.2",
    "audio/mp4",
    "audio/webm;codecs=opus",
  ])
    if (MediaRecorder.isTypeSupported?.(type)) return type;
  return null;
}

/** A take's name: its local start time, so takes sort and read as when they were made. */
export function takeName(start: Date, format: TakeFormat, type = ""): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  const stamp = `${start.getFullYear()}-${pad(start.getMonth() + 1)}-${pad(start.getDate())} ${pad(start.getHours())}.${pad(start.getMinutes())}.${pad(start.getSeconds())}`;
  const suffix =
    format === "wav" ? "wav" : type.includes("webm") ? "webm" : "m4a";
  return `Take ${stamp}.${suffix}`;
}

/** The sheet a recorded take declares: when, in what format, and with which treatment. */
export function takeSheet(
  take: Take,
  device: string,
  note: string,
): DeclaredSheet {
  const compressed = take.format === "aac";
  return {
    name: take.name,
    ...(device ? { device_label: device } : {}),
    ...(note ? { note } : {}),
    captured_at: take.started_at,
    original_format: {
      container: compressed
        ? take.blob.type.includes("webm")
          ? "webm"
          : "mp4"
        : "wav",
      codec: compressed
        ? take.blob.type.includes("opus")
          ? "opus"
          : "aac"
        : "pcm_s16le",
      ...(take.sample_rate ? { sample_rate: take.sample_rate } : {}),
      ...(take.channels ? { channels: take.channels } : {}),
      ...(compressed ? {} : { bit_depth: 16 }),
    },
    microphone: { requested: take.requested, granted: take.granted },
    ...(take.location ? { location: take.location } : {}),
  };
}

/** Whether the page runs from the Home Screen shortcut rather than in Safari. */
export function standalone(): boolean {
  return (
    (navigator as any).standalone === true ||
    (typeof matchMedia === "function" &&
      matchMedia("(display-mode: standalone)").matches)
  );
}

/** A take that holds no sound is refused here, before it is kept or sent. */
function empty(): never {
  throw new Error("No sound reached the recorder; nothing was kept");
}

type Session = {
  stop: () => Promise<Take>;
  cancel: () => void;
};

/** What is known of a take when it begins: enough to rebuild it from its kept parts. */
export type TakeStart = {
  format: TakeFormat;
  started_at: string;
  /** The rate and channels the parts are written at (WAV), when Khipu Remote writes them. */
  sample_rate?: number;
  channels?: number;
  /** The container a compressed take is written in. */
  mime?: string;
  requested: Treatment;
  granted: Treatment;
};

/** Construct a MediaRecorder, falling back cleanly if the browser rejects audioBitsPerSecond. */
export function createMediaRecorder(
  stream: MediaStream,
  type: string,
  channels: number,
  Ctor: typeof MediaRecorder = MediaRecorder,
): MediaRecorder {
  try {
    return new Ctor(stream, {
      mimeType: type,
      audioBitsPerSecond: 192000 * channels,
    });
  } catch {
    return new Ctor(stream, { mimeType: type });
  }
}

/**
 * Record from the microphone. `onLevel` receives the peak (0..1) and the seconds so far.
 * The take ends by itself when the track ends, the page is hidden (iOS stops a web page's
 * microphone then) or the arrival's bound is reached; `cut` says which.
 */
export async function record({
  format,
  channels,
  onLevel,
  onCut,
  onStart,
  onPart,
  onMuted,
}: {
  format: TakeFormat;
  channels: 1 | 2;
  onLevel: (peak: number, seconds: number) => void;
  onCut: (reason: string) => void;
  /** Called once the microphone and the engine run, with what a recovery needs. */
  onStart?: (start: TakeStart) => void;
  /** Each part of the take as it is written (about ten seconds), with the seconds it reaches. */
  onPart?: (part: Blob, index: number, seconds: number) => void;
  /** The system took the microphone away (a call, Siri) or gave it back. */
  onMuted?: (muted: boolean) => void;
}): Promise<Session> {
  if (!navigator.mediaDevices?.getUserMedia)
    throw new Error(
      "This browser gives the page no microphone. On a phone, open the page over the tailnet's https address.",
    );
  const requested = requestedTreatment(channels);
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
      echoCancellation: false,
      noiseSuppression: false,
      autoGainControl: false,
      sampleRate: SAMPLE_RATE,
      channelCount: channels,
    },
  });
  const track = stream.getAudioTracks()[0];
  const granted = grantedTreatment(track?.getSettings?.() ?? {});
  // A capture context: it records and never plays, so the playback session does not hold it.
  // Loaded here: the guard patches the page's audio when imported, and the app has it already.
  const { captureContext } = await import("../playbackGuard");
  const context = captureContext({ sampleRate: SAMPLE_RATE });
  await context.resume().catch(() => {});
  if (context.state !== "running") {
    // Said now, not when the take is stopped and found empty.
    for (const t of stream.getTracks()) t.stop();
    void context.close().catch(() => {});
    throw new Error(
      "The phone's audio engine did not start for the recorder. Tap Record again; if it stays silent, record from Safari",
    );
  }
  // Every node ends here, a stream sink, and never at the speakers.
  const sink = context.createMediaStreamDestination();
  // The rate of the capture context, which is the rate a WAV take is written at. It is not
  // what the microphone was granted: that is only what its track reports, and stays as reported.
  const rate = context.sampleRate;
  const source = context.createMediaStreamSource(stream);
  const started = new Date();
  const startedAt = performance.now();
  const seconds = () => (performance.now() - startedAt) / 1000;
  let cut: string | null = null;
  let finish: (() => void) | null = null;
  let released = false;
  let wake: { release: () => Promise<void> } | null = null;
  const awake = async () => {
    try {
      const lock =
        (await (navigator as any).wakeLock?.request("screen")) ?? null;
      if (released) {
        void lock?.release().catch(() => {});
        return;
      }
      wake = lock;
    } catch {
      wake = null; // The screen may sleep; the take says so if it is cut.
    }
  };
  void awake();
  const end = (reason: string) => {
    if (cut || !finish) return;
    cut = reason;
    onCut(reason);
    finish();
  };
  const hidden = () => {
    if (document.visibilityState === "hidden")
      end("The page was hidden or the screen locked; the take ends there");
  };
  document.addEventListener("visibilitychange", hidden);
  track?.addEventListener("ended", () =>
    end("The system ended the microphone; the take ends there"),
  );
  // A call or Siri takes the microphone without ending the track: the take goes on, silent.
  track?.addEventListener("mute", () => onMuted?.(true));
  track?.addEventListener("unmute", () => onMuted?.(false));
  const release = () => {
    if (released) return;
    released = true;
    document.removeEventListener("visibilitychange", hidden);
    for (const t of stream.getTracks()) t.stop();
    const currentWake = wake;
    wake = null;
    void currentWake?.release().catch(() => {});
    void context.close().catch(() => {});
  };

  if (format === "aac") {
    const type = compressedType();
    if (!type) {
      release();
      throw new Error(
        "This browser cannot record a compressed take; choose WAV.",
      );
    }
    let meter: ReturnType<typeof setInterval> | null = null;
    let recorder: MediaRecorder;
    try {
      recorder = createMediaRecorder(stream, type, channels);
    } catch (error) {
      release();
      throw error;
    }
    const parts: Blob[] = [];
    let size = 0;
    // Kept on the phone in parts of about ten seconds, so a page that is closed mid-take
    // leaves what was recorded until then. The parts joined in order are the file.
    let batch: Blob[] = [];
    let kept = 0;
    const keep = () => {
      if (!batch.length) return;
      onPart?.(new Blob(batch), kept++, seconds());
      batch = [];
    };
    recorder.ondataavailable = (event) => {
      if (!event.data.size) return;
      parts.push(event.data);
      batch.push(event.data);
      if (batch.length >= 10) keep();
      size += event.data.size;
      if (size > ARRIVAL_BYTES - 1024 * 1024)
        end("The take reached the 96 MiB an arrival holds");
    };
    let resolveStopped: (() => void) | null = null;
    const stopped = new Promise<void>((resolve) => {
      resolveStopped = resolve;
      recorder.onstop = () => resolve();
    });
    recorder.onerror = () => {
      end("The browser's recorder stopped unexpectedly; the take ends there");
      resolveStopped?.();
    };
    finish = () => {
      if (recorder.state !== "inactive") recorder.stop();
    };
    try {
      recorder.start(1000);
    } catch (error) {
      release();
      throw error;
    }
    const analyser = context.createAnalyser();
    analyser.fftSize = 2048;
    source.connect(analyser);
    analyser.connect(sink);
    const samples = new Float32Array(analyser.fftSize);
    meter = setInterval(() => {
      analyser.getFloatTimeDomainData(samples);
      let peak = 0;
      for (const value of samples) peak = Math.max(peak, Math.abs(value));
      onLevel(peak, seconds());
    }, 100);
    onStart?.({
      format: "aac",
      started_at: started.toISOString(),
      ...(granted.sample_rate ? { sample_rate: granted.sample_rate } : {}),
      ...(granted.channel_count ? { channels: granted.channel_count } : {}),
      mime: recorder.mimeType || type,
      requested,
      granted,
    });
    const take = async (): Promise<Take> => {
      finish?.();
      await stopped;
      if (meter !== null) clearInterval(meter);
      release();
      const blob = size
        ? new Blob(parts, { type: recorder.mimeType || type })
        : empty();
      return {
        blob,
        name: takeName(started, "aac", blob.type),
        format: "aac",
        seconds: seconds(),
        started_at: started.toISOString(),
        sample_rate: granted.sample_rate,
        channels: granted.channel_count,
        requested,
        granted,
        cut,
      };
    };
    return {
      stop: take,
      cancel: () => {
        finish?.();
        if (meter !== null) clearInterval(meter);
        release();
      },
    };
  }

  try {
    await context.audioWorklet.addModule("/remote-recorder.worklet.js");
  } catch (error) {
    release();
    throw new Error(
      `The recorder could not load in this browser (${error instanceof Error ? error.message : "worklet refused"}); choose AAC or send a file.`,
    );
  }
  if (released || document.visibilityState === "hidden") {
    release();
    throw new Error(
      "The page was hidden or the screen locked while opening the recorder",
    );
  }
  let node: AudioWorkletNode;
  try {
    node = new AudioWorkletNode(context, "khipu-recorder", {
      channelCount: channels,
      channelCountMode: "explicit",
      numberOfInputs: 1,
      // A node with no output is never pulled by the graph: it outputs silence to the sink.
      numberOfOutputs: 1,
      outputChannelCount: [1],
    });
  } catch (error) {
    release();
    throw error;
  }
  const writer = new PcmWriter(channels, rate, (part, index) =>
    onPart?.(part, index, writer.frames / rate),
  );
  const limit = longestSeconds(rate, channels) * rate;
  let last = 0;
  // The loudest block since the meter was last drawn, so a short transient still shows.
  let loudest = 0;
  let drained: (() => void) | null = null;
  const done = new Promise<void>((resolve) => {
    drained = resolve;
  });
  node.port.onmessage = (event) => {
    if (event.data?.done) {
      drained?.();
      return;
    }
    if (cut && writer.frames >= limit) return;
    const received: Float32Array[] = event.data.channels;
    if (!received?.length) return;
    writer.push(received);
    const frames = writer.frames;
    loudest = Math.max(loudest, event.data.peak);
    const now = performance.now();
    if (now - last > 80) {
      last = now;
      onLevel(loudest, frames / rate);
      loudest = 0;
    }
    if (frames >= limit) end("The take reached the 96 MiB an arrival holds");
  };
  source.connect(node);
  node.connect(sink);
  onStart?.({
    format: "wav",
    started_at: started.toISOString(),
    sample_rate: rate,
    channels,
    requested,
    granted,
  });
  finish = () => node.port.postMessage("stop");
  const take = async (): Promise<Take> => {
    finish?.();
    // The processor sends what it gathered and says it is done; a closed engine never answers.
    await Promise.race([
      done,
      new Promise((resolve) => setTimeout(resolve, 500)),
    ]);
    node.port.onmessage = null;
    source.disconnect();
    release();
    return {
      blob: writer.frames ? writer.finish() : empty(),
      name: takeName(started, "wav"),
      format: "wav",
      seconds: writer.frames / rate,
      started_at: started.toISOString(),
      sample_rate: rate,
      channels,
      requested,
      granted,
      cut,
    };
  };
  return {
    stop: take,
    cancel: () => {
      finish?.();
      node.port.onmessage = null;
      release();
    },
  };
}
