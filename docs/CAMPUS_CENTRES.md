# Campus catalogue centres

The audit covers all 51 catalogue entries using only local OSM extracts in
`tools/cache`. Coordinates are latitude, longitude in WGS84. The audit uses a
local azimuthal equidistant projection centred on each build override and
rounds distances to the nearest metre. Run `python tools/campus_centres.py`
for the measurements from the current catalogue. Use `--catalogue PATH`
with an earlier copy of `tools/universities.yaml` to reproduce the offsets for
the original points below.

The computed centre is the area centroid of the largest named
`amenity=university` polygon for the main campus. For split sites, the audit
uses the largest parcel within 400 m of the build override when one exists.
This keeps detached branches such as Michigan's North Campus out of the
measurement for the central campus. The audit matches the catalogue name
and known OSM spellings. Where the cache has no matching university polygon,
the fallback is the centroid of the combined building footprints in the
campus extract. This weights buildings by area, counts overlaps once, and
can include nearby non-campus buildings. The boundary test also accepts
named `amenity=college` polygons. Northeastern's boundary is available in
the MIT extract.

The catalogue column shows the point before the audit. **Catalogue offset**
and **build offset** are distances to the computed centre. **Boundary gap** is
the pre-audit catalogue point's distance to the selected campus polygon, with
zero meaning inside or on its boundary. The test applies its 400 m limit to
this gap. The edit threshold applies to the catalogue-to-centroid offset.
Six catalogue points move to centroids over 400 m away where the matched
geometry identifies the main campus. The recommendations call out cases
where the centroid would move the marker into water, an outlying parcel, or
away from the academic core. Five campuses have no usable local OSM extract.

UW–Madison's catalogue point is 864 m from the Bascom Hill build override.
The OSM centroid is 818 m from the catalogue point and 1,667 m from the
override. Ohio State's catalogue point is 1,631 m from the Oval override
and 173 m from the centroid of the polygon spanning both sides of campus.

| ID | Catalogue point | Computed centre | Catalogue offset (m) | Build override | Build offset (m) | Boundary gap (m) | OSM basis | Recommendation |
| --- | --- | --- | ---: | --- | ---: | ---: | --- | --- |
| stanford | 37.427500, -122.169700 | 37.430196, -122.170204 | 303 | 37.427500, -122.169700 | 303 | 0 | `way/29268613` | Keep. |
| mit | 42.360100, -71.094200 | 42.359008, -71.094539 | 124 | 42.359400, -71.092500 | 174 | 0 | `relation/65066` | Keep. |
| berkeley | 37.871900, -122.258500 | 37.874810, -122.241478 | 1,532 | 37.872200, -122.259500 | 1,612 | 0 | `relation/2814221` | Keep. Centroid lands at Lawrence Berkeley National Laboratory. |
| yale | 41.316300, -72.922300 | 41.315395, -72.925164 | 260 | 41.309800, -72.928500 | 681 | 0 | `relation/3861723` | Keep. |
| columbia | 40.807500, -73.962600 | 40.807962, -73.962567 | 51 | 40.807700, -73.962100 | 49 | 0 | `way/732228095` | Keep. |
| vanderbilt | 36.144700, -86.802700 | 36.142984, -86.803783 | 214 | 36.147000, -86.803000 | 451 | 0 | `way/131042264` | Keep. |
| utd | 32.985800, -96.750100 | 32.987036, -96.750144 | 137 | 32.986800, -96.749500 | 66 | 0 | `relation/7316239` | Keep. |
| harvard | 42.377000, -71.116700 | 42.376880, -71.115691 | 84 | 42.374400, -71.116700 | 288 | 0 | `relation/2415825` | Keep. |
| uoft | 43.662900, -79.395700 | 43.663894, -79.396048 | 114 | 43.662500, -79.395500 | 161 | 0 | `relation/18447148` | Keep. |
| northwestern | 42.056500, -87.675300 | 42.055485, -87.675154 | 113 | 42.053000, -87.675500 | 277 | 0 | `relation/2105485` | Keep. |
| uchicago | 41.788600, -87.598700 | 41.790865, -87.600451 | 291 | 41.789000, -87.599500 | 222 | 0 | `relation/13117436` | Keep. |
| georgetown | 38.907600, -77.072300 | — | — | 38.907600, -77.072700 | — | — | No extract | Unverified. Catalogue is 35 m from the build override. |
| penn | 39.952200, -75.193200 | 39.949532, -75.196609 | 415 | 39.951500, -75.194000 | 312 | 189 | `relation/2594845` | Keep. The largest nearby parcel centres on the medical campus. The catalogue point is at College Green. |
| northeastern | 42.339800, -71.089200 | 42.338842, -71.089034 | 107 | 42.339800, -71.089200 | 107 | 0 | `relation/3905196` | Keep. |
| cornell | 42.453400, -76.473500 | 42.451115, -76.472934 | 258 | 42.448200, -76.484000 | 966 | 0 | `relation/11625564` | Updated (campus fidelity) to the Arts Quad, 42.4486, -76.4839: the old point is in east campus, ~1 km from the academic core the build centres on. |
| princeton | 40.343100, -74.655100 | 40.339728, -74.658134 | 455 | 40.347800, -74.659000 | 899 | 0 | `relation/6365145` | Keep. The centroid is beside Springdale Golf Club, near the south edge of the build. |
| cmu | 40.443300, -79.943600 | 40.443483, -79.942858 | 66 | 40.443000, -79.944000 | 111 | 0 | `way/25795401` | Keep. |
| uw-madison | 43.076600, -89.412500 | 43.079484, -89.421735 | 818 | 43.075500, -89.402000 | 1,667 | 0 | `relation/7144092` | Keep under the centroid rule. The centroid falls in Lake Mendota, 127 m outside the polygon. Bascom Hill is the build’s academic-core reference. |
| ucsb | 34.414000, -119.848900 | 34.415799, -119.863018 | 1,313 | 34.412700, -119.847500 | 1,467 | 0 | `relation/12409275` | Keep. The centroid falls in Isla Vista housing, 187 m outside the polygon. |
| michigan | 42.278000, -83.738200 | 42.279357, -83.735361 | 278 | 42.277000, -83.738200 | 351 | 0 | `relation/3990210` | Keep. |
| ucla | 34.069900, -118.443800 | 34.071067, -118.445463 | 201 | 34.072200, -118.442000 | 343 | 0 | `relation/7493269` | Keep. |
| wellesley | 42.293600, -71.306100 | 42.297641, -71.302952 | 519 | 42.293000, -71.306000 | 574 | 0 | Footprints. College boundary `way/123423313`. | Keep. The footprint estimate includes buildings beyond the college boundary. |
| tamu | 30.618700, -96.336500 | 30.613092, -96.352059 | 1,616 | 30.615400, -96.341400 | 1,054 | 0 | `relation/8556620` | Keep. The centroid is in the veterinary complex west of the academic build centre. |
| uva | 38.033600, -78.508000 | 38.039713, -78.512949 | 806 | 38.034500, -78.504000 | 976 | 0 | `relation/4218705` | Keep. The centroid falls 225 m outside the polygon and beyond the build radius. |
| umass | 42.386800, -72.530100 | 42.390707, -72.528268 | 459 | 42.388800, -72.528500 | 213 | 0 | `relation/9361144` | Updated. Centroid near Campus Pond and the Student Union. |
| waterloo | 43.472300, -80.544900 | 43.470194, -80.544385 | 238 | 43.470500, -80.543000 | 117 | 0 | `relation/11680616` | Keep. |
| ucsd | 32.880100, -117.234000 | 32.878358, -117.236149 | 279 | 32.880000, -117.237500 | 222 | 0 | `way/25822522` | Keep. |
| purdue | 40.423700, -86.921200 | 40.428570, -86.926472 | 702 | 40.426500, -86.914500 | 1,042 | 0 | `relation/12444296` | Keep. The centroid falls on the Gold Intramural Fields beyond the build radius. |
| uiuc | 40.107400, -88.227200 | 40.075886, -88.223706 | 3,512 | 40.107500, -88.227200 | 3,523 | 0 | `relation/12299045` | Keep. The centroid falls 3.5 km south of the Main Quad build centre. |
| manipal | 13.352500, 74.792800 | — | — | 13.352500, 74.792800 | — | — | No extract | Unverified. Catalogue is 0 m from the build override. |
| colgate | 42.817800, -75.537800 | 42.815840, -75.539152 | 244 | 42.817600, -75.536600 | 286 | 0 | `way/344307894` | Keep. |
| imperial | 51.498800, -0.174900 | — | — | 51.498500, -0.175500 | — | — | No extract | Unverified. Catalogue is 53 m from the build override. |
| alabama | 33.214000, -87.539100 | 33.212369, -87.539567 | 186 | 33.210400, -87.545900 | 630 | 0 | `way/89748187` | Keep. |
| ecu | 35.606600, -77.366400 | 35.606936, -77.366650 | 44 | 35.607000, -77.366000 | 59 | 0 | `relation/9950699` | Keep. |
| gatech | 33.775600, -84.396300 | 33.776813, -84.397728 | 189 | 33.773500, -84.395500 | 421 | 0 | `relation/3341535` | Keep. |
| bits-pilani | 28.364000, 75.587000 | 28.358594, 75.588424 | 615 | 28.363000, 75.587500 | 497 | 0 | `way/31121508` | Updated. Centroid at main Pilani campus. |
| ut-austin | 30.284900, -97.734100 | 30.284632, -97.734465 | 46 | 30.286100, -97.739400 | 502 | 0 | `relation/1701848` | Keep. |
| vt | 37.228400, -80.423400 | 37.222524, -80.426200 | 698 | 37.227200, -80.422200 | 629 | 0 | `relation/1214378` | Updated. The main Blacksburg campus centroid is in Litton Reaves Lot. |
| merrimack | 42.668000, -71.122500 | 42.667267, -71.125873 | 288 | 42.669500, -71.124000 | 292 | 0 | Footprints. College boundary `way/593543956`. | Keep. |
| south-carolina | 33.998800, -81.027400 | 33.993281, -81.028894 | 628 | 33.998400, -81.028000 | 574 | 0 | `relation/19034646` | Updated. Centroid at central campus near Student Financial Aid. |
| eiu | 39.481800, -88.175600 | 39.477937, -88.176720 | 440 | 39.482500, -88.175500 | 517 | 0 | `relation/19667660` | Updated. Centroid at south academic quad area. |
| babson | 42.298000, -71.265000 | 42.298820, -71.265609 | 104 | 42.299000, -71.265500 | 22 | 0 | Footprints. College boundary `way/588785843`. | Keep. |
| jadavpur | 22.498900, 88.371400 | — | — | 22.498900, 88.371400 | — | — | No extract | Unverified. Catalogue is 0 m from the build override. |
| rice | 29.717400, -95.401800 | 29.717198, -95.402715 | 91 | 29.718600, -95.399800 | 322 | 0 | `way/45185995` | Keep. |
| ohio-state | 40.006700, -83.030500 | 40.005513, -83.029193 | 173 | 40.000000, -83.013500 | 1,473 | 0 | `relation/306632` | Keep under the 400 m rule. The polygon spans West Campus and the Oval. The Oval is the build’s academic-core reference. |
| uf | 29.643600, -82.354900 | 29.642796, -82.357195 | 239 | 29.649000, -82.343000 | 1,537 | 0 | `relation/18432136` | Keep. |
| lsu | 30.413300, -91.180000 | 30.406568, -91.186402 | 967 | 30.414000, -91.180000 | 1,028 | 0 | `way/38501878` | Keep. The centroid is by Alex Box Stadium, beyond the build radius. |
| uw | 47.655300, -122.303500 | — | — | 47.656000, -122.309000 | — | — | No extract | Unverified. Catalogue is 420 m from the build override. |
| uga | 33.948000, -83.377300 | 33.941339, -83.374211 | 792 | 33.955500, -83.374500 | 1,571 | 0 | `relation/21071510` | Keep. The centroid is in the veterinary complex south of the North Campus build. |
| ubc | 49.260600, -123.246000 | 49.265606, -123.251110 | 670 | 49.267000, -123.252500 | 185 | 115 | `relation/1424987` | Updated. Centroid at main Vancouver academic campus. |
| pku | 39.992800, 116.305500 | 39.991179, 116.304118 | 215 | 39.992500, 116.302000 | 233 | 0 | `way/1330709889` | Keep. |
