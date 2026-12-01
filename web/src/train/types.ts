export type TrainRecord = {
  id: string;
  kind: string;
  sources: string[];
  parents: string[];
  created_at: string;
  body: Record<string, any>;
  /** Cycle attempts only: derived from the receipt, the live worker or neither. */
  status?: string;
  receipt?: string | null;
  cancel_requested?: boolean;
  content_state?: "withheld";
};
export type Status = {
  recovery?: Pick<
    TrainRecord,
    "id" | "kind" | "status" | "receipt" | "cancel_requested" | "content_state"
  >[];
  storage: { state: string; reason?: string };
  roles: { id: string; available: boolean; reason: string }[];
  recipes: { id: string; name: string; available: boolean; reason: string }[];
};
export type CorpusRow = {
  key: string;
  family: string | null;
  source: string;
  kind: string;
  status: string;
  sha256: string;
  exposure: string;
  future_use: string;
};
export type Snapshot = {
  status: Status;
  corpus: {
    rows: CorpusRow[];
    total: number;
    source_families: number;
    withheld: number;
    coverage: { state: string };
  };
  records: TrainRecord[];
};
