# Robust map data downloads

Overpass XML and JSON downloads now share three mirrors with per-process health scores and cooldowns. The client rotates after failures, retries with exponential backoff and jitter, and honors both forms of `Retry-After`. If the available mirrors cannot complete a timed-out query, the client splits the bbox along its longer axis and retries smaller tiles. It merges complete tiles by OSM type and ID before publishing the cache entry.

3DEP exports, staged 3DEP tiles, Copernicus tiles, and Geofabrik extracts use the same retry policy for transient HTTP and connection failures. Interrupted downloads can resume across runs when the server provides a validator and supports byte ranges. A full response restarts the download safely. Completed downloads and cache metadata publish with atomic renames. Existing Overpass and DEM cache keys remain compatible.

Campus builds still fall back from 3DEP to Copernicus. The neighbourhood pipeline still uses Geofabrik for OSM and now falls back from staged 3DEP tiles to Copernicus. Zone metadata credits the DEM source used by the build. Geometry generation and binary layouts were left unchanged.

## Retrying campus failures

The campus builder records failed IDs in `build/university-cache/failures.json` by default and prints the build counts and elevation sources. To retry only the recorded campuses, pass the same `--cache-dir` as the original run if it used a custom path.

```sh
tools/.venv/bin/python tools/build_universities_zones.py --retry-failed
```

The earlier build predates the failures file. To target its three known problem campuses directly, run:

```sh
tools/.venv/bin/python tools/build_universities_zones.py --only georgetown,northeastern,uw-madison --force
```

## Verification

- 38 pytest checks passed across download recovery, university zones, neighbourhoods, university configuration, and campus fidelity. Socket connections were blocked during the run.
- Mocked responses covered backoff and jitter, both `Retry-After` forms, mirror health and rotation, 504 and runtime-timeout bbox splitting, XML and JSON merges, atomic cache refresh, DEM resume and fallback, and `--retry-failed` selection.
- `git diff --check` passed. Live mirrors and a full live campus build were outside verification.
- The request contained conflicting commit instructions. The work is uncommitted.
