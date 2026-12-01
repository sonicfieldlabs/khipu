/** Local wall-clock time for a timestamp; the full ISO value goes in a title. */
export function clockText(value?: string): string {
  if (!value) return "--:--:--";
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "--:--:--";
  return date.toLocaleTimeString("en-GB", { hour12: false });
}

export function dateText(value?: string): string {
  if (!value) return "";
  const date = new Date(value);
  return Number.isFinite(date.getTime())
    ? date.toLocaleDateString("en-GB", {
        day: "numeric",
        month: "short",
        year: "numeric",
      })
    : "";
}

export function duration(seconds?: number): string {
  if (seconds === undefined || !Number.isFinite(seconds)) return "–:––";
  const whole = Math.round(seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

export const shortId = (value: string) =>
  value.length > 14 ? `${value.slice(0, 6)}…${value.slice(-5)}` : value;
