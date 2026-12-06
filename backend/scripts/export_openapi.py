"""Export live FastAPI OpenAPI schema to backend/docs/openapi.json verbatim (UTF-8 LF)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from huey_pi_workflow.api import create_app  # noqa: E402


def export_openapi() -> Path:
    app = create_app()
    schema = app.openapi()
    out_path = BACKEND_ROOT / "docs" / "openapi.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(schema, indent=2, sort_keys=False) + "\n"
    out_path.write_text(text, encoding="utf-8", newline="\n")
    return out_path


if __name__ == "__main__":
    exported = export_openapi()
    print(f"Exported OpenAPI schema ({exported.stat().st_size} bytes) to {exported.name}")
