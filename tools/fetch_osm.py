#!/usr/bin/env python3
"""Fetch OSM data for regions in regions.yaml into tools/cache/ (cached; use --force to refresh).

    tools/.venv/bin/python tools/fetch_osm.py paloalto
    tools/.venv/bin/python tools/fetch_osm.py --all
"""
import argparse

import osm_common as oc


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("regions", nargs="*")
    ap.add_argument("--all", action="store_true", help="every region in regions.yaml")
    ap.add_argument("--force", action="store_true", help="re-download even if cached")
    a = ap.parse_args()
    cfg = oc.load_config()
    ids = list(cfg["regions"]) if a.all else a.regions
    if not ids:
        ap.error("name a region or pass --all")
    for rid in ids:
        if rid not in cfg["regions"]:
            ap.error(f"unknown region {rid!r}; known: {', '.join(cfg['regions'])}")
        print(oc.fetch_region(rid, force=a.force))


if __name__ == "__main__":
    main()
