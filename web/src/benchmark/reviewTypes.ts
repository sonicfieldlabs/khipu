type Criterion = {
  weight: number;
  anchors: string[];
  reference_requirement: string;
};
export type Rubric = {
  exercise: string;
  criteria: Record<string, Criterion>;
  penalty: { maximum: number };
};
export type Grade = {
  score: number | null;
  rationale: string;
  quote: string;
  reference_assertions: string[];
};
export type Task = {
  id: string;
  sha256: string;
  text: string;
  blinding: string;
  rubric: Rubric;
  adjudication_reviews?: {
    id: string;
    grades: Record<string, Grade>;
    penalties: Penalty[];
    claims: Claim[];
    prediction: string;
    refusal: boolean;
  }[];
  reference: {
    description: string;
    assertions: {
      id: string;
      criterion: string;
      text: string;
      basis: string;
      source: string;
    }[];
  };
};
export type Penalty = {
  severity: string;
  quote: string;
  rationale: string;
  reference_assertion: string;
};
export type Claim = {
  quote: string;
  kind: string;
  support: string;
  reference_assertions: string[];
};
export type ReviewFields = {
  reviewer: string;
  grades: Record<string, Grade>;
  prediction: string;
  refusal: boolean;
  adjudication: string;
  penalties: Penalty[];
  claims: Claim[];
};
