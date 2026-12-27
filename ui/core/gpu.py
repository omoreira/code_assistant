"""Sample GPU usage from ``nvidia-smi``; ``None`` when there is no GPU.

Used by the dashboard to show whether the GPU is engaged while a model call is
running. Never raises: a missing binary, missing driver or a timeout simply
mean "no GPU information".
"""

from __future__ import annotations

import subprocess
from typing import Any, Dict, Optional

_FIELDS = "name,utilization.gpu,memory.used,memory.total,temperature.gpu"


def gpu_stats(timeout: float = 2.0) -> Optional[Dict[str, Any]]:
    """Return ``{name, utilization, memory_used_mb, memory_total_mb, temperature_c}``.

    The first GPU reported by ``nvidia-smi`` is used.
    """
    command = [
        "nvidia-smi",
        "--query-gpu={}".format(_FIELDS),
        "--format=csv,noheader,nounits",
    ]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    lines = (result.stdout or "").strip().splitlines()
    if not lines:
        return None
    parts = [part.strip() for part in lines[0].split(",")]
    if len(parts) < 5:
        return None
    try:
        return {
            "name": parts[0],
            "utilization": float(parts[1]),
            "memory_used_mb": float(parts[2]),
            "memory_total_mb": float(parts[3]),
            "temperature_c": float(parts[4]),
        }
    except ValueError:
        return None
