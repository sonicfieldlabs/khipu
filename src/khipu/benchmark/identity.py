"""Durable ownership is distinct from a currently admitted activation."""


def workspace_id(workspace):
    if workspace is None:
        return None
    identifier = workspace.get("id") if isinstance(workspace, dict) else None
    if not isinstance(identifier, str) or not identifier:
        raise ValueError("Invalid workspace identity")
    return identifier


def same_workspace(left, right):
    return workspace_id(left) == workspace_id(right)
