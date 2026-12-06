#!/usr/bin/env python3
"""Write data/manifest.json from tools/regions.yaml: every region whose data/regions/<id>/region.json exists
and every zone whose data/zones/<id>/zone.json exists (in regions.yaml order). With the private overlay
(private/regions.yaml, gitignored) it also writes data/private/manifest.json listing the private regions
and zones built under data/private/. Safe to re-run.

    tools/.venv/bin/python tools/pack.py
"""
import json

import osm_common as oc


def build_manifest(data_dir=None, cfg=None, private=False):
    """Manifest dict for the public data (private=False) or the private overlay (private=True)."""
    data_dir = data_dir or oc.data_root(private)
    cfg = cfg or oc.load_config()

    def pick(kind, fname):
        return [k for k, v in (cfg.get(kind) or {}).items()
                if bool((v or {}).get("_private")) == bool(private) and (data_dir / kind / k / fname).exists()]

    return {"format": 1, "regions": pick("regions", "region.json"), "zones": pick("zones", "zone.json")}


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
