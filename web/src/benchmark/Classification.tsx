export type ClassificationCoverage = {
  contract: string;
  policy_sha256: string;
  source_plan_sha256: string;
  gold_assurance: string;
  arms: {
    arm: string;
    total: number;
    reviewed: number;
    assessable: number;
    excluded: number;
    missing_gold: number;
    states: Record<string, number>;
    macro_f1: number | null;
    outcomes: unknown[];
  }[];
};

export default function Classification({
  value,
}: {
  value?: ClassificationCoverage;
}) {
  return (
    <section aria-label="Fart classification coverage">
      <h3>Fart classification coverage</h3>
      {!value ? (
        <p>
          Current classification coverage is unavailable. Reopen the comparison
          to verify its evidence.
        </p>
      ) : (
        <>
          <p>
            Operational coverage v2 · {value.gold_assurance}. Scientific ranking
            remains disabled.
          </p>
          <div
            className="benchmark-table-scroll"
            role="region"
            aria-label="Classification coverage by arm"
            tabIndex={0}
          >
            <table>
              <caption>
                Canonical Fart trials · missing judging is not an observed
                abstention
              </caption>
              <thead>
                <tr>
                  <th>Arm</th>
                  <th>Total</th>
                  <th>Reviewed</th>
                  <th>Missing review</th>
                  <th>Failed execution</th>
                  <th>Other unfinished execution</th>
                  <th>Observed undetermined</th>
                  <th>Refusal</th>
                  <th>Missing label</th>
                  <th>Assessable</th>
                  <th>Excluded</th>
                  <th>Diagnostic macro F1</th>
                </tr>
              </thead>
              <tbody>
                {value.arms.map((arm) => (
                  <tr key={arm.arm}>
                    <th scope="row">{arm.arm}</th>
                    <td>{arm.total}</td>
                    <td>{arm.reviewed}</td>
                    <td>{arm.states.missing_review}</td>
                    <td>{arm.states.execution_failed}</td>
                    <td>
                      {arm.states.execution_cancelled +
                        arm.states.execution_unknown +
                        arm.states.execution_incomplete}
                    </td>
                    <td>{arm.states.undetermined}</td>
                    <td>{arm.states.refused}</td>
                    <td>{arm.missing_gold}</td>
                    <td>{arm.assessable}</td>
                    <td>{arm.excluded}</td>
                    <td>
                      {arm.macro_f1 === null
                        ? "Unassessable"
                        : arm.macro_f1.toFixed(3)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <small>
            Metrics include only completed execution with a resolved selected
            review and a known label. Observed undetermined predictions and
            refusals count against recall. Missing, single or disputed reviews
            and unsuccessful execution are excluded. Labels remain
            user-declared.
          </small>
          <details>
            <summary>Inspect classification policy and outcomes</summary>
            <pre>{JSON.stringify(value, null, 2)}</pre>
          </details>
        </>
      )}
    </section>
  );
}
