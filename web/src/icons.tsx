/** Khipu's local icon set (DESIGN.md §5): a 24 px grid, a 1.5 px stroke, currentColor. */
const paths = {
  quick: "M7 5.5v13l11-6.5z",
  discovery:
    "M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17zM15.5 8.5l-2 5-5 2 2-5z",
  chain:
    "M10 14a3.5 3.5 0 0 0 5 0l3-3a3.5 3.5 0 0 0-5-5l-1 1M14 10a3.5 3.5 0 0 0-5 0l-3 3a3.5 3.5 0 0 0 5 5l1-1",
  loop: "M4.5 12a6.5 6.5 0 0 1 11.3-4.4M19.5 12a6.5 6.5 0 0 1-11.3 4.4M16 3.5v4.5h-4.5M8 20.5V16h4.5",
  swarm:
    "M7 8.5a2 2 0 1 0 0-.01M17 8.5a2 2 0 1 0 0-.01M12 17a2 2 0 1 0 0-.01M8.5 10l2.5 5M15.5 10L13 15M9 8.5h6",
  modulation: "M3.5 12c2-5 4-5 5.5 0s3.5 5 5.5 0 4-5 6 0",
  signals:
    "M12 12.5v7M9 9.5a4.2 4.2 0 0 1 6 0M6.5 7a7.8 7.8 0 0 1 11 0M12 11.5h.01",
  listening:
    "M5 14v-2a7 7 0 0 1 14 0v2M5 14h2.5v5H6a1 1 0 0 1-1-1zM19 14h-2.5v5H18a1 1 0 0 0 1-1z",
  document: "M7 3.5h7l4 4v13H7zM14 3.5v4h4M9.5 12h5M9.5 15.5h5",
  acoustics: "M5 19.5v-5M9 19.5v-11M13 19.5V11M17 19.5V6M21 19.5v-7",
  memory: "M4.5 7.5h15v4h-15zM5.5 11.5v8h13v-8M10 15h4",
  routing: "M6 4.5v15M6 12c0-4 12-2 12-7.5M18 19.5c0-5-12-3.5-12-7.5",
  reasoning:
    "M9 18.5h6M10 21h4M12 3.5a6 6 0 0 1 3.5 10.9V16h-7v-1.6A6 6 0 0 1 12 3.5z",
  generation: "M3.5 12h2l2-5 3 10 3-12 3 9 2-2h2",
  models:
    "M12 3.5l7.5 4.2v8.6L12 20.5l-7.5-4.2V7.7zM4.5 7.7L12 12l7.5-4.3M12 12v8.5",
  monitor: "M3.5 12h4l2.5-6 4 12 2.5-6h4",
  station: "M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17zM10 8.5v7l5.5-3.5z",
  observatory:
    "M12 12m-2 0a2 2 0 1 0 4 0a2 2 0 1 0-4 0M3.5 12c3.5-6 13.5-6 17 0M3.5 12c3.5 6 13.5 6 17 0",
  history: "M12 3.5a8.5 8.5 0 1 1-8.1 5.9M3.5 4.5v4.5H8M12 7.5V12l3 2",
  train: "M4 5h16v14H4zM8 9h8M8 13h5M16 12v4M14 14h4",
  eval: "M4.5 4.5h15v15h-15zM8 12.5l2.5 2.5 5.5-6",
  workspaces: "M3.5 6.5h6l2 2h9v10h-17z",
  settings: "M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4",
  menu: "M4 7h16M4 12h16M4 17h16",
  rail: "M4.5 5h15v14h-15zM9.5 5v14",
  close: "M6 6l12 12M18 6L6 18",
  lock: "M7 11V8a5 5 0 0 1 10 0v3M5.5 11h13v9h-13z",
  play: "M8 5.5v13l10-6.5z",
  now: "M12 8.5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7zM5 6.5a9 9 0 0 0 0 11M19 6.5a9 9 0 0 1 0 11",
  sessions: "M4.5 5.5h15v13h-15zM8 9.5h8M8 12.5h8M8 15.5h5",
  line: "M5 6.5h2M10 6.5h9M5 12h2M10 12h9M5 17.5h2M10 17.5h9",
  connections:
    "M8 8.5a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM22 15.5a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM7.5 10l9 4",
} as const;

export type IconName = keyof typeof paths;

export function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  return (
    <svg
      className="icon"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      aria-hidden="true"
      focusable="false"
    >
      <path d={paths[name]} />
    </svg>
  );
}
