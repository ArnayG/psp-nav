# Adding a neighbourhood from an address (`tools/add_neighborhood.py`)

One command turns an address into a walkable zone and a 2D region, reusing every existing builder. A
neighbourhood's "look" is captured in a **style profile**, so the next place starts from a matching profile
instead of from scratch.

```
tools/.venv/bin/python tools/add_neighborhood.py "ADDRESS" --id myplace [--radius-mi 2] [--private] \
    [--streetview auto|api|browser|off] [--profile auto|<existing profile id>] [--stage all|geocode|osm|streetview|style|build|preview]
```

## Stages (each is cached and resumable; artifacts go under `<root>/places/<id>/`)
`<root>` is `private/` for `--private` (the default for anything entered by address), otherwise `tools/places/`.
1. **geocode:** offline first, using the cached TIGER address ranges + state OSM pbf (tools/find_address.py).
   An online geocoder runs only with `--online-geocode`. Output: `place.yaml` (lat, lon, matched building
   footprint if any, state).
2. **osm:** download (or reuse) the Geofabrik state extract under tools/cache/, then clip to the radius.
3. **streetview:** sample points along residential streets (about one per 60 m, both sides, capped at e.g.
   200 images) plus 4 views of the target house.
   - `api` uses the Google Street View Static API with a key from `private/keys.ini` (`[google] streetview_key=`).
     It calls the free metadata endpoint first and skips points without panoramas.
   - `browser` writes `streetview_todo.md`, a list of Maps URLs (lat, lon, heading) for a browser agent to
     screenshot into `streetview/`.
   - `off` skips this stage.
   - Images are private-only and never committed.
4. **style:** derive a style profile (below) from the images.
   - Automatically: facade/roof/trim palette clustering on the image regions classified as wall/roof.
   - Optionally: a vision hook command (configurable in private/keys.ini as `[style] vision_cmd=`) that
     reads the images and writes the qualitative fields as YAML.
   - Without images, it picks the nearest existing profile by region and era (OSM `start_date`, building
     sizes).
5. **build:** append the region and zone entries to `<root>/regions.yaml` (private) or tools/regions.yaml
   (public), run build_tiles/build_zone/pack with the profile, and generate a sim GPX from the address.
6. **preview:** eye-level renders at the Street View sample spots, saved side by side with the photos in
   `compare/`, plus a score (palette distance, height and roof-type agreement) printed per spot.

## Style profile schema (`style_profiles/<id>.yaml`; public generic profiles live in tools/style_profiles/)
```yaml
id: midwest_2000s_traditional
base_style: midwest_suburb            # existing zone style used for sky/trees/props
house_types:                          # weights sum to 1
  - {type: two_storey_traditional, weight: 0.6, floors: 2, roof: cross_gable, garage: front_load_2, porch: covered_small}
  - {type: ranch, weight: 0.25, floors: 1, roof: hip, garage: front_load_2, porch: stoop}
  - {type: two_storey_side_load, weight: 0.15, floors: 2, roof: hip, garage: side_load_3, porch: covered_full}
materials:
  front_brick_share: 0.55             # share of houses with brick on the front (below the sill line for 2-storey houses)
  brick:  [["#8a4b3a", 0.5], ["#a0624a", 0.3], ["#6e3b2e", 0.2]]   # colour, weight
  siding: [["#c9bba3", 0.35], ["#9aa0a3", 0.25], ["#e8e2d4", 0.25], ["#7d8a7a", 0.15]]
  roof:   [["#4a4542", 0.6], ["#5b524b", 0.3], ["#3a3a3c", 0.1]]
  trim: "#f4f1ea"
  shutters: [["#2b2b2b", 0.4], ["#1f3550", 0.3], ["#4a2a22", 0.3], ["none", 0.0]]
features: {dormer_share: 0.1, chimney_share: 0.3, window_grids: true, coach_lights: true}
lot: {driveway_width_m: 5.5, mailbox: post_black, street_tree_spacing_m: 18, sidewalk: both, curb: rolled, fences_share: 0.2}
```
Builders read the profile through `tools/style_profile.py` (`load_profile`, `sample_house(seed)`), so new
features become profile fields instead of code forks.

### What the builders read today (`tools/style_profile.py`)
- `load_profile(id | path)` looks in `private/style_profiles/` first, then `tools/style_profiles/`. A
  profile may set `parent: <id>`; fields it leaves out come from the parent (`materials`, `features`
  and `lot` are merged key by key).
- `sample_house(profile, seed)` returns one deterministic house: `type`, `floors`, `roof`
  (`gable` | `hip` | `cross_gable`), `garage` (`none`, `front_load_1..3`, `side_load_2..3`), `porch`
  (`none`, `stoop`, `covered_small`, `covered_full`), `brick` + `brick_mode` (`full` = the whole front
  and its street gables, `lower` = ground floor under siding, or none), `siding`, `roof_col`, `trim`,
  `shutters` (or none), `door`, `garage_door`, `pitch_deg`, `gable_pitch_deg`, `front_gables`,
  `mailbox`.
- Extra optional fields: `materials.full_brick_share`, `materials.door`, `materials.garage_door`,
  `roof_pitch_deg: [lo, hi]`, `front_gable_pitch_deg: [lo, hi]`, `front_gables: [[count, weight], ...]`,
  and per house type `brick: full | lower | none | any`.
- Zones: `style_profile: <id>` sets the zone default (midwest_suburb defaults to
  `midwest_2000s_traditional`); `style_profiles: [<id> | {id:, area: [[lat, lon], ...]}]` applies
  profiles inside areas (a profile's own `area` field is used when the entry has none). Areas of
  private places belong in the private overlay only.
- The midwest builders (`house.house()` and `house.footprint_house()`, argument `spec=`) build from the
  sample: steep street gables, shuttered windows, full brick fronts, side-load garages (door on the side
  wall, driveway beside the house), sky-tinted glass. `features.dormer_share` / `chimney_share` /
  `coach_lights` and the `lot` fields other than `mailbox` are not built yet.
- Florida (`base_style: florida_suburb`; default profile `florida_2000s_stucco`, others
  `florida_ne_2000s`, `florida_2010s_coastal`):
  - Per house type `build: stucco | craftsman`. `stucco` is the hip-roof stucco builder. `craftsman`
    uses the street-gable/garage-wing builder with siding; in Florida profiles `brick` means stacked stone
    (lower front on 2-storey houses only).
  - `materials.roof_tile` (palette) with `materials.tile_share`: clay barrel tile instead of shingle on
    that share of stucco houses (never on craftsman). Returned as `tile`, along with `build`.
- `lot.layout` overrides the zone's procedural lot style inside the profile's area. Keys: `spacing`,
  `setback`, `w`, `d` ([lo, hi] m); `side_yard` (m, default 2.5); `pack` (retry each street lot at
  quarter/half shifts so lots fill tight streets); `pool`, `lanai`, `street_tree`, `front_tree`, `car`
  (shares); `pool_in_woods` (back-yard pools and cages may cut into mapped woods, as in subdivisions
  backing onto conservation land); `lamp_variant` (0 cobra head, 1 black post-top lantern);
  `lamp_spacing` (m).
- Entrance props (`tools/models/entry_props.py`): `barrier=gate|lift_gate` nodes on private residential
  streets get a gate (two lantern pillars, dark swing leaves). Where a gated street meets a
  tertiary-or-bigger road, an entry monument (stone base, plank sign wall, pillars) goes beside the
  entrance if the verge is free. Retention ponds get `pond_fountain` aerator sprays.
