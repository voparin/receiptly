"""
The committed api/openapi.json must match what the code serves.
The Android client is generated from that file, so drift breaks the app silently.
Fix a failure by running `make api-spec` and committing the result — and if the
change is not purely additive, treat it as a breaking (high-risk) API change.
"""
import json
from pathlib import Path

from web.api import openapi_json, openapi_spec

SPEC_PATH = Path(__file__).resolve().parents[2] / "api" / "openapi.json"


def test_committed_spec_matches_code():
    assert SPEC_PATH.exists(), "api/openapi.json missing — run `make api-spec`"
    committed = json.loads(SPEC_PATH.read_text())
    assert committed == openapi_spec(), "api/openapi.json is stale — run `make api-spec`"


def test_committed_spec_is_canonically_formatted():
    assert SPEC_PATH.read_text() == openapi_json(), "reformat with `make api-spec`"


def test_spec_excludes_html_routes():
    paths = openapi_spec()["paths"]
    assert paths and all(p.startswith("/api/v1/") for p in paths)


def test_protected_routes_declare_bearer_auth():
    for path, ops in openapi_spec()["paths"].items():
        for method, op in ops.items():
            if path == "/api/v1/health":
                assert "security" not in op
            else:
                assert op.get("security") == [{"HTTPBearer": []}], f"{method.upper()} {path}"


def test_operation_ids_are_unique_handler_names():
    ids = [op["operationId"] for ops in openapi_spec()["paths"].values() for op in ops.values()]
    assert len(ids) == len(set(ids))
    assert "receipt_detail" in ids and all("api_v1" not in i for i in ids)
