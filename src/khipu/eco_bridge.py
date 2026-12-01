"""Fixed local Eco tools over Khipu's existing owner boundary.

This client carries the trusted host's owner context. ``agent:eco`` is research
attribution, never an authentication principal or a permission grant.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

MAX_REQUEST = 2 * 1024 * 1024
MAX_RESPONSE = 16 * 1024 * 1024
IDENTITY = "agent:eco"


class BridgeError(Exception):
    """A content-free boundary result; an unknown write outcome must not retry."""

    def __init__(self, code, *, status=None, outcome="not_dispatched", detail=None):
        super().__init__(code)
        self.code, self.status, self.outcome = code, status, outcome
        # An owner's refusal says why in one short sentence (a switch, a bound); never a body.
        self.detail = detail


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,255}", value):
        raise BridgeError("invalid_identifier")
    return quote(value, safe="")


def _encode(value):
    try:
        result = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raise BridgeError("invalid_json") from None
    if len(result) > MAX_REQUEST:
        raise BridgeError("request_too_large")
    return result


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


class LoopbackTransport:
    def __init__(self, origin):
        try:
            url = urlsplit(origin)
            valid = (
                url.scheme == "http"
                and url.hostname in {"127.0.0.1", "::1"}
                and url.port
                and not url.username
                and not url.password
                and url.path in {"", "/"}
                and not url.query
                and not url.fragment
            )
        except (ValueError, TypeError):
            valid = False
        if not valid:
            raise BridgeError("explicit_loopback_origin_required")
        self.origin = origin.rstrip("/")
        self.opener = build_opener(ProxyHandler({}), _NoRedirect())

    def __call__(self, method, path, payload, headers):
        request = Request(
            self.origin + path,
            data=payload,
            method=method,
            # JSON unless the caller names the type of a body it sends as bytes.
            headers={
                "Content-Type": "application/json",
                **headers,
                "Origin": self.origin,
                "Accept": "application/json",
            },
        )
        try:
            slow = path.endswith("/execute") or path == "/api/owner/arrivals"
            with self.opener.open(request, timeout=190 if slow else 30) as response:
                raw = response.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise BridgeError(
                        "response_too_large",
                        outcome="unknown" if method == "POST" else "read_failed",
                    )
                if response.headers.get_content_type() != "application/json":
                    raise BridgeError(
                        "invalid_owner_response",
                        outcome="unknown" if method == "POST" else "read_failed",
                    )
                value = json.loads(raw)
                return value, dict(response.headers)
        except HTTPError as exc:
            # Never copy private owner details, URLs or returned headers into logs. A refusal's
            # own short sentence (4xx, a string of at most 300 characters) is kept for the caller,
            # which scrubs what it answers.
            detail = None
            if 400 <= exc.code < 500:
                try:
                    said = json.loads(exc.read(4096)).get("detail")
                    detail = said if isinstance(said, str) and len(said) <= 300 else None
                except (ValueError, AttributeError, OSError):
                    detail = None
            raise BridgeError(
                "owner_refused",
                status=exc.code,
                detail=detail,
                outcome="unknown" if method == "POST" and exc.code >= 500 else "refused",
            ) from None
        except (URLError, TimeoutError, OSError, ValueError, RecursionError):
            raise BridgeError(
                "owner_unavailable", outcome="unknown" if method == "POST" else "read_failed"
            ) from None


@dataclass(frozen=True)
class ExecutionProposal:
    """Exact serialized proposal. Its digest binds payload, workspace and generation."""

    payload: bytes

    @property
    def sha256(self):
        return hashlib.sha256(self.payload).hexdigest()

    def inspect(self):
        return dict(
            contract="eco/execution-proposal/v1",
            status="proposed_not_executed",
            research_identity=IDENTITY,
            sha256=self.sha256,
            **json.loads(self.payload),
        )


class EcoBridge:
    def __init__(self, origin, workspace, generation, *, transport=None):
        _identifier(workspace)
        _identifier(generation)
        self.workspace, self.generation = workspace, generation
        # Validate the origin even when an in-process transport is supplied for tests.
        local = LoopbackTransport(origin)
        self._transport = transport or local
        self._headers = {"X-Khipu-Workspace": workspace, "X-Khipu-Generation": generation}

    def _call(self, method, path, value=None):
        runtime, _ = self._transport("GET", "/runtime.json", None, self._headers)
        workspace = runtime.get("workspace") if isinstance(runtime, dict) else None
        if (
            not isinstance(workspace, dict)
            or workspace.get("id") != self.workspace
            or workspace.get("generation") != self.generation
            or runtime.get("owner_controls") is not True
        ):
            raise BridgeError("workspace_changed")
        result, headers = self._transport(
            method, path, None if value is None else _encode(value), self._headers
        )
        headers = {k.lower(): v for k, v in headers.items()}
        if (
            headers.get("x-khipu-workspace") != self.workspace
            or headers.get("x-khipu-generation") != self.generation
        ):
            raise BridgeError(
                "workspace_changed", outcome="unknown" if method == "POST" else "read_failed"
            )
        if not isinstance(result, (dict, list)):
            raise BridgeError(
                "invalid_owner_response", outcome="unknown" if method == "POST" else "read_failed"
            )
        return result

    def _scope(self, scope_path):
        kinds = ["workspace", "workflow", "swarm", "run", "invocation"]
        if (
            not isinstance(scope_path, list)
            or not scope_path
            or scope_path[0] != {"kind": "workspace", "ref": self.workspace}
        ):
            raise BridgeError("invalid_scope")
        previous = -1
        for item in scope_path:
            if (
                not isinstance(item, dict)
                or set(item) != {"kind", "ref"}
                or item["kind"] not in kinds
            ):
                raise BridgeError("invalid_scope")
            current = kinds.index(item["kind"])
            if item["kind"] not in {"workspace", "workflow"}:
                raise BridgeError("coordinator_scope_unavailable")
            if current <= previous:
                raise BridgeError("invalid_scope")
            _identifier(item["ref"])
            previous = current

    def capabilities(self):
        value = self._call("GET", "/api/owner/inscriptions/capabilities")
        if (
            value.get("contract") != "oida/representation-execution/v1"
            or value.get("workspace_ref") != self.workspace
            or not value.get("actor_ref")
        ):
            raise BridgeError("incompatible_owner")
        return value

    def providers(self):
        return self._call("GET", "/api/owner/inscriptions/providers")

    def models(self, provider_id):
        return self._call(
            "GET", "/api/owner/inscriptions/providers/" + _identifier(provider_id) + "/models"
        )

    def profiles(self, scope_path):
        self._scope(scope_path)
        return self._call(
            "GET",
            "/api/owner/listening-profiles?" + urlencode({"scope_path": json.dumps(scope_path)}),
        )

    def revision(self, revision_ref):
        return self._call(
            "GET", "/api/owner/listening-profiles/revisions/" + _identifier(revision_ref)
        )

    def records(self, limit=50, output_kind=None, *, form=None, query=None, cursor=None):
        if (
            type(limit) is not int
            or not 1 <= limit <= 200
            or output_kind not in {None, "account", "work"}
        ):
            raise BridgeError("invalid_record_query")
        if any(
            v is not None and (not isinstance(v, str) or len(v) > n)
            for v, n in ((form, 200), (query, 200), (cursor, 43))
        ):
            raise BridgeError("invalid_record_query")
        params = {
            "limit": limit,
            **{
                k: v
                for k, v in dict(
                    output_kind=output_kind, form=form, query=query, cursor=cursor
                ).items()
                if v is not None
            },
        }
        return self._call("GET", "/api/owner/history/inscriptions?" + urlencode(params))

    def record(self, record_id):
        return self._call("GET", "/api/owner/history/inscriptions/" + _identifier(record_id))

    def execution(self, operation_ref):
        return self._call("GET", "/api/owner/inscriptions/executions/" + _identifier(operation_ref))

    def prepare_return(
        self, record_id, representation_ref, context_basis="independent", account_refs=None
    ):
        _identifier(representation_ref)
        if context_basis not in {"independent", "informed", "shared_analysis"}:
            raise BridgeError("invalid_context_basis")
        refs = [] if account_refs is None else account_refs
        if not isinstance(refs, list) or len(refs) > 32:
            raise BridgeError("invalid_account_refs")
        for ref in refs:
            _identifier(ref)
        if context_basis == "independent" and refs:
            raise BridgeError("independent_context_has_accounts")
        value = self._call(
            "POST",
            "/api/owner/history/inscriptions/" + _identifier(record_id) + "/revisit",
            dict(
                representation_ref=representation_ref,
                context_basis=context_basis,
                account_refs=refs,
            ),
        )
        if value.get("status") != "prepared_not_executed":
            raise BridgeError("unexpected_revisit_result")
        return value

    def propose_execution(self, request):
        allowed = {
            "source",
            "source_ref",
            "intent",
            "provider_id",
            "model_id",
            "scope_path",
            "authority_ref",
            "remember",
            "selection",
            "context_inputs",
            "context_selections",
            "return_to",
            "expected_profile_generation",
        }
        required = {"intent", "provider_id", "model_id", "scope_path", "remember"}
        if not isinstance(request, dict) or set(request) - allowed or required - set(request):
            raise BridgeError("invalid_execution_request")
        if (
            request["intent"] not in {"listen", "sound", "relisten"}
            or type(request["remember"]) is not bool
            or (request.get("source") is None) == (request.get("source_ref") is None)
        ):
            raise BridgeError("invalid_execution_request")
        _identifier(request["provider_id"])
        if (
            not isinstance(request["model_id"], str)
            or not request["model_id"].strip()
            or len(request["model_id"]) > 512
        ):
            raise BridgeError("explicit_model_required")
        self._scope(request["scope_path"])
        return ExecutionProposal(
            _encode(dict(workspace=self.workspace, generation=self.generation, request=request))
        )

    def execute(self, proposal, *, expected_sha256, execute=False):
        if (
            execute is not True
            or not isinstance(proposal, ExecutionProposal)
            or proposal.sha256 != expected_sha256
        ):
            raise BridgeError("explicit_exact_proposal_required")
        value = json.loads(proposal.payload)
        if value.get("workspace") != self.workspace or value.get("generation") != self.generation:
            raise BridgeError("workspace_changed")
        # Revalidate even proposals constructed outside propose_execution.
        checked = self.propose_execution(value.get("request"))
        if checked.payload != proposal.payload:
            raise BridgeError("invalid_execution_proposal")
        self.capabilities()
        return self._call("POST", "/api/owner/inscriptions/execute", value["request"])


def main():
    parser = argparse.ArgumentParser(
        description="Eco's local Khipu read/preparation tools. JSON arguments on stdin; no execution command."
    )
    operations = {
        name: name
        for name in (
            "capabilities",
            "providers",
            "models",
            "profiles",
            "revision",
            "records",
            "record",
            "execution",
            "prepare_return",
            "propose_execution",
        )
    }
    parser.add_argument("operation", choices=operations)
    args = parser.parse_args()
    try:
        client = EcoBridge(
            os.environ.get("ECO_KHIPU_ORIGIN", ""),
            os.environ.get("ECO_KHIPU_WORKSPACE", ""),
            os.environ.get("ECO_KHIPU_GENERATION", ""),
        )
        raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            raise BridgeError("request_too_large")
        arguments = json.loads(raw or b"{}")
        if not isinstance(arguments, dict):
            raise BridgeError("invalid_arguments")
        result = getattr(client, operations[args.operation])(**arguments)
        if isinstance(result, ExecutionProposal):
            result = result.inspect()
        print(
            json.dumps(
                dict(research_identity=IDENTITY, context="local-owner", value=result),
                ensure_ascii=False,
            )
        )
    except (BridgeError, ValueError, TypeError, RecursionError) as exc:
        print(
            json.dumps(
                dict(
                    error=exc.code if isinstance(exc, BridgeError) else "invalid_arguments",
                    outcome=exc.outcome if isinstance(exc, BridgeError) else "not_dispatched",
                )
            ),
            file=sys.stderr,
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
