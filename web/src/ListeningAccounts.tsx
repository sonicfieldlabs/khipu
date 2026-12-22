/** Read only the current permission-checked view. No stored card supplies a claim. */
type Invocation = {
  actual?: { provider_id?: string; model_id?: string } | null;
  effort?: string;
};
export type Account = {
  listening_id: string;
  harness_id?: string;
  context_policy?: string;
  invocations: Invocation[];
  claims: { category: string; confidence?: string; statement: string }[];
  limitations: string[];
};

export function harnessName(id?: string) {
  switch (id) {
    case "oida":
      return "Oída";
    case "codex":
      return "Codex";
    case "antigravity":
      return "Antigravity";
    default:
      return "";
  }
}

export function modelNames(accounts: Account[] = []) {
  return [
    ...new Set(
      accounts.flatMap((a) =>
        a.invocations.flatMap((i) =>
          i.actual?.model_id ? [i.actual.model_id] : [],
        ),
      ),
    ),
  ];
}

export function ListeningAccounts({ accounts = [] }: { accounts?: Account[] }) {
  return (
    <>
      {accounts
        .filter((a) => a.invocations.length)
        .map((account) => {
          const direct =
            account.harness_id === "codex" ||
            account.harness_id === "antigravity";
          return (
            <section
              key={account.listening_id}
              aria-label="Listening attribution"
            >
              <h4>
                {harnessName(account.harness_id) || "Attributed"} listening
              </h4>
              {account.invocations.map((pass, i) => (
                <p key={i} className="break">
                  {[
                    pass.actual?.provider_id,
                    pass.actual?.model_id?.split("/").pop() ||
                      "Model unconfirmed",
                    pass.effort && pass.effort + " effort",
                    account.context_policy,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              ))}
              {direct && (
                <>
                  <ol>
                    {account.claims.map((claim, i) => (
                      <li key={i}>
                        <strong>{claim.category}</strong>
                        {claim.confidence &&
                          " · " + claim.confidence + " confidence"}
                        <p>{claim.statement}</p>
                      </li>
                    ))}
                  </ol>
                  <strong>Listening limits</strong>
                  {account.limitations.map((text, i) => (
                    <p key={i}>{text}</p>
                  ))}
                </>
              )}
            </section>
          );
        })}
    </>
  );
}
