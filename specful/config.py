"""Store paths from the config file."""

from __future__ import annotations

from pathlib import Path

from specful._utils import load_toml_file
from specful.errors import StoreError


def load_paths(config_path: str | Path) -> tuple[Path, Path]:
    """Return (graders root, work dir), resolved; creates the work dir."""
    cfg = Path(config_path).resolve()
    data = load_toml_file(cfg, StoreError)
    store = data.get("store")
    if not isinstance(store, dict):
        raise StoreError("missing [store] in config")
    paths = []
    for key in ("graders", "work"):
        raw = store.get(key)
        if not isinstance(raw, str) or not raw:
            raise StoreError(f"missing [store].{key} in config")
        p = Path(raw)
        paths.append((p if p.is_absolute() else cfg.parent / p).resolve())
    graders, work = paths
    try:
        work.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StoreError(f"could not create work folder {work}: {exc}") from exc
    return graders, work
