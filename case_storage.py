"""Local, atomic persistence for the five study cases."""

import json
import math
import os
from pathlib import Path
import tempfile


def validate_features(features):
    if not isinstance(features, list):
        raise ValueError("Saved drawings must be a list.")
    for entry in features:
        if entry["kind"] not in ("Draw solar panels", "Draw higher roof"):
            raise ValueError("Unknown drawing type.")
        if entry["geometry"]["type"] not in ("Polygon", "MultiPolygon"):
            raise ValueError("Saved drawing must be a polygon.")
        for field in ("extra_height", "area_override"):
            value = entry.get(field)
            if value is not None and (not math.isfinite(float(value)) or float(value) <= 0):
                raise ValueError("Areas and heights must be positive finite numbers.")
        entry["geometry_key"] = json.dumps(entry["geometry"], sort_keys=True)
    return features


def load_case(path):
    path = Path(path)
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != 1:
        raise ValueError("Unsupported saved case version.")
    return validate_features(data["features"])


def save_case(path, features):
    validate_features(features)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"version": 1, "features": features}, stream, allow_nan=False)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
