export type Metric = {
  value: number | null;
  reported: number;
  missing: number;
  aggregation: string;
};
export type ModelGroup = {
  evidence_class: string;
  key: string;
  unit: string;
  provider: string | null;
  model: string | null;
  deployment: string | null;
  count: number;
  statuses: Record<string, number>;
  model_latency_ms: Metric;
  owner_wall_ms: Metric;
  input_tokens: Metric;
  output_tokens: Metric;
  cost_usd: Metric;
};
export type Activity = {
  key: string;
  unit: string;
  provider: string | null;
  model: string | null;
  deployment: string | null;
  requested_model: string | null;
  status: string;
  latency_ms: number | null;
  latency_basis: string | null;
};
export type Receipt = {
  key: string;
  source: string;
  id: string;
  kind: string;
  status: string;
  created_at: string | null;
  updated_at: string | null;
  completed_at: string | null;
  duration_ms: number | null;
  sha256: string;
  source_contract: string | null;
  record_ids: string[];
  activities: Activity[];
  history_url: string | null;
  station_url: string | null;
  origin: string;
  evidence_class: string;
  evaluation_level: string;
  input_availability: string;
};
export type SourceCoverage = {
  source: string;
  locator: string;
  state: string;
  total: number | null;
  scanned: number;
  retained: number;
  visible: number;
  withheld: number;
  invalid: number;
  oversized: number;
  pages: number;
  cursor: number;
  high_water: number | null;
  has_more: boolean;
};
export type BenchmarkData = {
  contract: string;
  workspace: { id: string; generation: string; name: string } | null;
  checked_at: string;
  storage: string;
  source_mode: string;
  cohort: string;
  total: number;
  offset: number;
  limit: number;
  has_more: boolean;
  rows: Receipt[];
  index: {
    comparison?: {
      matching: number;
      changed: number;
      unindexed: number;
      no_longer_visible: number;
    };
    state: string;
    entries: number | null;
    job: { id: string; state: string; finished_at?: string } | null;
  };
  coverage: {
    state: string;
    visible: number;
    withheld: number;
    sources: SourceCoverage[];
    limitations: string[];
    finished_at: string;
  };
  summary: {
    receipts: number;
    statuses: Record<string, number>;
    models: ModelGroup[];
  };
  choices: {
    sources: string[];
    kinds: string[];
    statuses: string[];
    models: ModelGroup[];
  };
};
export type ReceiptDetail = {
  receipt: Receipt;
  checked_at: string;
  content_policy: string;
};
