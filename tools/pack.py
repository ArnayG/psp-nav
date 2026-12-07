#!/usr/bin/env python3
"""Write data/manifest.json from tools/regions.yaml: every region whose data/regions/<id>/region.json exists
and every zone whose data/zones/<id>/zone.json exists (in regions.yaml order). With the private overlay
(private/regions.yaml, gitignored) it also writes data/private/manifest.json listing the private regions
and zones built under data/private/. Safe to re-run.

    tools/.venv/bin/python tools/pack.py
"""
import json
import tempfile

import osm_common as oc


def university_ready(data_dir, rid):
    return all(path.is_file() and path.stat().st_size > 0 for path in (
        data_dir / "regions" / rid / "tiles.pak",
        data_dir / "regions" / rid / "region.json",
        data_dir / "zones" / rid / "chunks.pak",
        data_dir / "zones" / rid / "height.bin",
        data_dir / "zones" / rid / "zone.json",
    ))


def write_json(path, value):
    content = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    if path.is_file() and json.loads(path.read_text(encoding="utf-8")) == value:
        return
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        temp_path = path.parent / f.name
        try:
            f.write(content)
            f.close()
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)


def build_manifest(data_dir=None, cfg=None, private=False):
    """Manifest dict for the public data (private=False) or the private overlay (private=True).
    Public manifests also list every fully built university campus linked from data/universities.json."""
    data_dir = data_dir or oc.data_root(private)
    cfg = cfg or oc.load_config()

    def pick(kind, fname):
        return [k for k, v in (cfg.get(kind) or {}).items()
                if bool((v or {}).get("_private")) == bool(private) and (data_dir / kind / k / fname).exists()]

    regions, zones = pick("regions", "region.json"), pick("zones", "zone.json")
    catalogue = data_dir / "universities.json"
    if not private and catalogue.is_file():
        for row in json.loads(catalogue.read_text(encoding="utf-8"))["universities"]:
            rid = f"u_{row['id']}"
            if row.get("region") == row.get("zone") == rid and university_ready(data_dir, rid):
                regions.append(rid)
                zones.append(rid)
    return {"format": 1, "regions": regions, "zones": zones}


def main():
    cfg = oc.load_config()
    for private in (False, True):
        if private and not oc.PRIVATE_CONFIG.exists():
            continue
        m = build_manifest(cfg=cfg, private=private)
        out = oc.data_root(private) / "manifest.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(m) + "\n")
        for kind in ("regions", "zones"):
            missing = [k for k, v in (cfg.get(kind) or {}).items()
                       if bool((v or {}).get("_private")) == private and k not in m[kind]]
            if missing:
                print(f"note: {'private ' if private else ''}{kind} not built yet: {', '.join(missing)}")
        print(f"wrote {out.relative_to(oc.REPO)}: {json.dumps(m) if not private else '(private)'}")


if __name__ == "__main__":
    main()
