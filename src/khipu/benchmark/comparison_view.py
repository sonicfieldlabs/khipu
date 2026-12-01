"""Read-only drill-down of the evidence already bound by a comparison."""


def evidence(evaluations, identifier):
    comparison = evaluations.comparison(identifier)
    body = comparison["body"]
    rows = []
    for binding in body["evaluation_bindings"]:
        evaluation = evaluations.read(binding["evaluation_id"])
        rows.append(
            {
                "evaluation_id": evaluation["id"],
                "sha256": evaluation["sha256"],
                "selection": evaluation["body"]["selection"],
                "reviews": binding["reviews"],
            }
        )
    return {
        "comparison_id": comparison["id"],
        "sha256": comparison["sha256"],
        "campaigns": [
            evaluations.campaigns.detail(body["configuration"][key])
            for key in ("campaign_a", "campaign_b")
        ],
        "evaluations": rows,
    }
