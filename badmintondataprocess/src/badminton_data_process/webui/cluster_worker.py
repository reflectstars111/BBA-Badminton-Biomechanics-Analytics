from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

from badminton_data_process.pipeline.full import run_full_analysis
from badminton_data_process.webui.adapter import (
    resolve_mode_config,
    shuttle_backend_overrides,
    stroke_classification_overrides,
)


def main() -> int:
    request_path = Path(sys.argv[1]).resolve()
    payload = json.loads(request_path.read_text(encoding="utf-8"))
    try:
        root = Path(payload["root"])
        run_full_analysis(
            Path(payload["input_video"]),
            run_id=payload["run_id"],
            config_path=resolve_mode_config(root, payload["input_kind"], payload["view_kind"]),
            root=root,
            runs_dir=Path(payload["runs_dir"]) if payload.get("runs_dir") else None,
            config_overrides=(
                {"shot_speed": {"enabled": payload.get("enable_shot_speed", True),
                                "net_top_points": payload.get("net_top_points")},
                 **shuttle_backend_overrides(root, payload.get("shuttle_backend", "default")),
                 **stroke_classification_overrides(root),
                 **({"court_calibration": {
                    "reference_points": payload["manual_reference_points"],
                    "max_out_of_bounds_ratio": 0.35,
                }} if payload.get("manual_reference_points") is not None else {})}
            ),
        )
    except Exception as exc:  # noqa: BLE001 - persist the remote failure for WebUI
        request_path.with_suffix(".error.json").write_text(
            json.dumps({"message": str(exc), "traceback": traceback.format_exc()}, ensure_ascii=True),
            encoding="utf-8",
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
