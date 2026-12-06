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
