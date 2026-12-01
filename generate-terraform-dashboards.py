#!/usr/bin/env python3
"""
Fetch Groundcover dashboards and generate Terraform configuration.

Outputs a dashboards_terraform/ directory with provider config and one
groundcover_dashboard resource file per dashboard.

Usage:
    export GROUNDCOVER_API_KEY="..."
    export GROUNDCOVER_BACKEND_ID="..."
    python3 generate-terraform-dashboards.py

Catalog-installed dashboards are skipped. Their preset follows the catalog
and the API rejects edits. Set GROUNDCOVER_INCLUDE_CATALOG=1 to emit them
anyway.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

API_KEY = os.getenv("GROUNDCOVER_API_KEY", "")
BACKEND_ID = os.getenv("GROUNDCOVER_BACKEND_ID", "")
BASE_URL = os.getenv("GROUNDCOVER_BASE_URL", "https://api.groundcover.com").rstrip("/")
INCLUDE_CATALOG = os.getenv("GROUNDCOVER_INCLUDE_CATALOG", "").lower() in ("1", "true", "yes")
HEREDOC_MARKER = "GC_DASHBOARD_PRESET"


def make_request(url: str, method: str = "GET", data: Optional[bytes] = None) -> Tuple[Optional[object], Optional[str]]:
    """Make an authenticated HTTP request. Returns (payload, error)."""
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "X-Backend-Id": BACKEND_ID,
        "Content-Type": "application/json",
    }
    try:
        req = urllib.request.Request(url, headers=headers, data=data, method=method)
        with urllib.request.urlopen(req, timeout=60) as response:
            body = response.read().decode("utf-8")
            if not body.strip():
                return None, f"Empty response from {method} {url}"
            return json.loads(body), None
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        return None, f"{method} {url} failed: HTTP {exc.code} {detail}".strip()
    except Exception as exc:
        return None, f"{method} {url} failed: {exc}"


def unwrap_dashboards(payload: object) -> Optional[List[Dict]]:
    """Normalize list and wrapped list responses into a list of dashboards."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("dashboards", "data", "results", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        if "uuid" in payload or "name" in payload:
            return [payload]
    return None


def dashboard_id(dashboard: Dict) -> str:
    return str(dashboard.get("uuid") or dashboard.get("id") or "")


def has_preset(dashboard: Dict) -> bool:
    preset = dashboard.get("preset")
    if preset is None or preset == "":
        return False
    if isinstance(preset, (dict, list)):
        return True
    return isinstance(preset, str) and preset.strip() != ""


def is_catalog_dashboard(dashboard: Dict) -> bool:
    origin = str(dashboard.get("originType") or dashboard.get("origin_type") or "")
    source = str(dashboard.get("source") or "")
    return origin.lower() == "catalog" or source == "gc-catalog"


def fetch_dashboard(dashboard_uuid: str) -> Tuple[Optional[Dict], Optional[str]]:
    payload, error = make_request(f"{BASE_URL}/api/dashboards/{urllib.parse.quote(dashboard_uuid)}")
    if error:
        return None, error
    dashboards = unwrap_dashboards(payload)
    if not dashboards:
        return None, f"GET /api/dashboards/{dashboard_uuid} returned no dashboard"
    return dashboards[0], None


def fetch_dashboards() -> Tuple[Optional[List[Dict]], Optional[str], Optional[str]]:
    """Fetch active dashboards, including full presets.

    Returns (dashboards, source_label, error).
    """
    query = urllib.parse.urlencode({"status": "active"})
    endpoint = f"{BASE_URL}/api/dashboards?{query}"
    payload, error = make_request(endpoint)
    dashboards = unwrap_dashboards(payload) if payload is not None else None

    if dashboards is None:
        listed, list_error = fetch_dashboard_summaries()
        if listed is None:
            return None, None, error or list_error
        dashboards = listed
        endpoint = f"POST {BASE_URL}/api/dashboards/list"

    if dashboards and not all(has_preset(item) for item in dashboards):
        detailed = []
        for item in dashboards:
            if has_preset(item):
                detailed.append(item)
                continue
            item_id = dashboard_id(item)
            if not item_id:
                detailed.append(item)
                continue
            full, detail_error = fetch_dashboard(item_id)
            if detail_error or full is None:
                return None, None, detail_error or f"Missing dashboard {item_id}"
            detailed.append(full)
        dashboards = detailed

    return dashboards, endpoint, None


def fetch_dashboard_summaries() -> Tuple[Optional[List[Dict]], Optional[str]]:
    """Page through POST /api/dashboards/list. Summaries omit the preset."""
    collected: List[Dict] = []
    skip = 0
    limit = 200
    while True:
        body = json.dumps({"limit": limit, "skip": skip}).encode("utf-8")
        payload, error = make_request(f"{BASE_URL}/api/dashboards/list", method="POST", data=body)
        if error:
            return None, error
        page = unwrap_dashboards(payload) or []
        collected.extend(page)
        done = True
        if isinstance(payload, dict):
            done = bool(payload.get("done", True))
        if done or not page:
            break
        skip += limit
    return collected, None


def sanitize_resource_name(name: str) -> str:
    """Convert a dashboard name to a valid Terraform resource name."""
    sanitized = name.lower()
    sanitized = re.sub(r"[^a-z0-9_]", "_", sanitized)
    sanitized = re.sub(r"_+", "_", sanitized).strip("_")
    if sanitized and not sanitized[0].isalpha():
        sanitized = "dashboard_" + sanitized
    return sanitized or "dashboard"


def hcl_string(value: str) -> str:
    """Quote a string for an HCL attribute, including template escapes."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
        .replace("${", "$${")
        .replace("%{", "%%{")
    )
    return f'"{escaped}"'


def preset_json(preset: object) -> str:
    """Return pretty-printed preset JSON."""
    if isinstance(preset, str):
        parsed = json.loads(preset)
    else:
        parsed = preset
    return json.dumps(parsed, indent=2, ensure_ascii=False)


def preset_heredoc(preset_text: str) -> str:
    """Render preset JSON as a non-interpolating Terraform heredoc body."""
    escaped = preset_text.replace("${", "$${").replace("%{", "%%{")
    lines = escaped.splitlines() or [""]
    body = "\n".join(f"  {line}" for line in lines)
    return f"<<-{HEREDOC_MARKER}\n{body}\n  {HEREDOC_MARKER}"


def generate_terraform_resource(dashboard: Dict, resource_name: str) -> str:
    """Generate a groundcover_dashboard resource block."""
    lines = [
        f"# Existing dashboard UUID: {dashboard_id(dashboard)}",
        f"# Import before apply to avoid creating a duplicate:",
        f"#   terraform import groundcover_dashboard.{resource_name} {hcl_string(dashboard_id(dashboard))}",
        f'resource "groundcover_dashboard" "{resource_name}" {{',
        f"  name   = {hcl_string(str(dashboard.get('name') or resource_name))}",
    ]

    description = dashboard.get("description")
    if isinstance(description, str) and description.strip():
        lines.append(f"  description = {hcl_string(description)}")

    team = dashboard.get("team")
    if isinstance(team, str) and team.strip():
        lines.append(f"  team        = {hcl_string(team)}")

    tags = dashboard.get("tags") or []
    if isinstance(tags, list) and tags:
        rendered = "\n".join(f"    {hcl_string(str(tag))}," for tag in tags)
        lines.append("  tags = [")
        lines.append(rendered)
        lines.append("  ]")

    lines.append(f"  preset = {preset_heredoc(preset_json(dashboard['preset']))}")
    lines.append("}")
    lines.append("")
    return "\n".join(lines)


def provider_configuration() -> str:
    return '''terraform {
  required_providers {
    groundcover = {
      source  = "registry.terraform.io/groundcover-com/groundcover"
      version = ">= 1.0.0"
    }
  }
}

provider "groundcover" {
  api_key    = var.groundcover_api_key
  backend_id = var.groundcover_backend_id
}

variable "groundcover_api_key" {
  type        = string
  description = "groundcover API Key"
  sensitive   = true
}

variable "groundcover_backend_id" {
  type        = string
  description = "groundcover Backend ID"
}

'''


def unique_resource_name(name: str, used: set) -> str:
    resource_name = sanitize_resource_name(name)
    original = resource_name
    counter = 1
    while resource_name in used:
        resource_name = f"{original}_{counter}"
        counter += 1
    used.add(resource_name)
    return resource_name


def select_dashboards(dashboards: List[Dict]) -> Tuple[List[Dict], List[str]]:
    """Drop catalog dashboards unless explicitly included. Returns (kept, skip messages)."""
    kept = []
    skipped = []
    for dashboard in dashboards:
        name = str(dashboard.get("name") or dashboard_id(dashboard) or "unnamed")
        if is_catalog_dashboard(dashboard) and not INCLUDE_CATALOG:
            skipped.append(f"{name} (catalog install)")
            continue
        if not has_preset(dashboard):
            skipped.append(f"{name} (no preset)")
            continue
        try:
            preset_json(dashboard["preset"])
        except (TypeError, ValueError):
            skipped.append(f"{name} (preset is not valid JSON)")
            continue
        kept.append(dashboard)
    return kept, skipped


def write_terraform(dashboards: List[Dict], output_dir: str = "dashboards_terraform") -> List[str]:
    """Write provider and resource files. Returns created resource filenames."""
    os.makedirs(output_dir, exist_ok=True)
    provider_file = os.path.join(output_dir, "terraform.tf")
    with open(provider_file, "w", encoding="utf-8") as handle:
        handle.write(provider_configuration())

    used_names: set = set()
    created = []
    for index, dashboard in enumerate(dashboards, 1):
        title = str(dashboard.get("name") or "unnamed")
        resource_name = unique_resource_name(title, used_names)
        output_file = os.path.join(output_dir, f"dashboard_{resource_name}.tf")
        with open(output_file, "w", encoding="utf-8") as handle:
            handle.write(generate_terraform_resource(dashboard, resource_name))
        created.append(output_file)
        print(f"  [{index}/{len(dashboards)}] {title} -> {resource_name}")
    return created


def main() -> None:
    if not API_KEY or not BACKEND_ID or API_KEY == "your-api-key-here" or BACKEND_ID == "your-backend-id-here":
        print("Set GROUNDCOVER_API_KEY and GROUNDCOVER_BACKEND_ID before running.")
        print("Optional: GROUNDCOVER_BASE_URL (default https://api.groundcover.com)")
        print("Optional: GROUNDCOVER_INCLUDE_CATALOG=1 to include catalog installs")
        sys.exit(1)

    print("Fetching dashboards from Groundcover API...")
    print(f"Using Backend ID: {BACKEND_ID}\n")

    dashboards, endpoint, error = fetch_dashboards()
    if error or dashboards is None:
        print("Failed to fetch dashboards from the API.")
        if error:
            print(f"  {error}")
        print("\nCheck the API key, backend ID, and that this identity can read dashboards.")
        sys.exit(1)

    if not dashboards:
        print("No active dashboards found.")
        sys.exit(0)

    print(f"Found {len(dashboards)} active dashboard(s)")
    if endpoint:
        print(f"Fetched from: {endpoint}")

    selected, skipped = select_dashboards(dashboards)
    for message in skipped:
        print(f"  skipped {message}")
    if not INCLUDE_CATALOG and any("catalog install" in message for message in skipped):
        print("Catalog installs follow the catalog template. Set GROUNDCOVER_INCLUDE_CATALOG=1 to export them.")

    if not selected:
        print("No dashboards left to export.")
        sys.exit(0)

    print(f"\nConverting {len(selected)} dashboard(s) to Terraform...\n")
    output_dir = "dashboards_terraform"
    created = write_terraform(selected, output_dir)

    print(f"\nWrote provider configuration to {output_dir}/terraform.tf")
    print(f"Wrote {len(created)} dashboard resource file(s) in {output_dir}/")
    print("\nThese resources describe dashboards that already exist.")
    print("Import each one before apply, or Terraform will create a second copy.")
    print(f"\n  cd {output_dir}")
    print("  export TF_VAR_groundcover_api_key=\"$GROUNDCOVER_API_KEY\"")
    print("  export TF_VAR_groundcover_backend_id=\"$GROUNDCOVER_BACKEND_ID\"")
    print("  terraform init")
    print("  terraform plan")


def self_test() -> None:
    """Check resource rendering without calling the API."""
    dashboard = {
        "uuid": "be1ab276-8ab9-4a11-bc52-e998019c2425",
        "name": 'Home "Lab"',
        "description": "Uses ${cluster}",
        "team": "platform",
        "tags": ["prod", 'quote"tag'],
        "preset": {
            "schemaVersion": 3,
            "duration": "Last 1 hour",
            "variables": {},
            "widgets": [
                {
                    "id": "A",
                    "type": "widget",
                    "queries": [{"expr": 'cluster:"home" and ${cluster} %{if true}x%{endif}'}],
                }
            ],
            "layout": [],
        },
    }
    rendered = generate_terraform_resource(dashboard, "home_lab")
    assert 'resource "groundcover_dashboard" "home_lab"' in rendered
    assert 'name   = "Home \\"Lab\\""' in rendered
    assert "description = " in rendered and "$${cluster}" in rendered
    assert "team        = " in rendered and '"platform"' in rendered
    assert '"quote\\"tag"' in rendered
    assert "$${cluster}" in rendered.split("preset =", 1)[1]
    assert "%%{if true}" in rendered
    assert f"<<-{HEREDOC_MARKER}" in rendered
    assert rendered.strip().endswith("}")

    catalog = {"name": "K8s", "originType": "Catalog", "preset": {"schemaVersion": 8}}
    migration = {"name": "Moved", "originType": "MigrationAsset", "preset": "{\"schemaVersion\": 3}"}
    kept, skipped = select_dashboards([catalog, migration, {"name": "Empty"}])
    assert [item["name"] for item in kept] == ["Moved"]
    assert len(skipped) == 2
    assert sanitize_resource_name("123 CPU") == "dashboard_123_cpu"
    assert unique_resource_name("CPU", {"cpu"}) == "cpu_1"
    assert unwrap_dashboards({"dashboards": [{"name": "A"}], "done": True}) == [{"name": "A"}]
    print("self-test ok")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
    else:
        main()
