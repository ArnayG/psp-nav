# Campus styles and landmark picks

Public content for the university campus zones: style profiles in `tools/style_profiles/campus_*.yaml` and one
config per campus in `tools/campuses/<id>.yaml`. The config keys (`style_profile`, `centre`, `radius_m`, `landmarks`,
`extra_detail_areas`) follow the schema in [UNIVERSITIES.md](UNIVERSITIES.md#campus-configuration). Landmarks that
are not yet matched to an OSM id sit under `landmarks_pending`, which the builder ignores. Everything is facts: OSM ids
from the cached Overpass extracts, heights, column counts and capacities from public descriptions, and colours read off
aerial/3D imagery. Nothing is copied from any web campus simulator.

`tools/tests/test_campus_content.py` checks the profiles (weights sum to 1, hex colours) and that every catalogue
campus has a config with 2-5 landmarks of a known type.

## Style profile schema

A campus profile has `kind: campus` (the house-profile loader and tests skip `campus_*` files). All keys:

| Key | Meaning |
|---|---|
| id, kind, examples | profile id (= file stem), `campus`, campuses using it (kept in sync with tools/campuses) |
| `walls` | weighted wall mix: `{material, colour, weight}`; weights sum to 1; colour is the tint for tinted textures |
| `trim` | `{material, colour}` for window surrounds, cornices, quoins, copings |
| `roofs` | weighted roof mix like `walls` |
| `roof_shapes` | `{shape: weight}` used when OSM has no `roof:shape`: flat, gabled, hipped, pyramidal, mansard, gambrel, dome, skillion, hip_and_gable |
| `roof_pitch_deg` | `[lo, hi]` pitch for pitched roofs without `roof:angle` |
| `windows` | `pattern` (gothic_casement, colonial_sash, grid_sash, arched_deep, ribbon, punched_grid, sash_stone_surround, louvred_chajja, lattice_grid), `width_m`, `height_m`, `spacing_m`, `wall_ratio` (glazed share of a facade), `arched_share`, `frame`, `glass`, optional `shutters` / `fins` |
| `heights` | `storey_m`, `levels` ([[levels, weight]] when OSM and LiDAR give nothing), `default_m`, `tower_m` range |
| `landmark_defaults` | defaults for auto-detected landmarks: `tower` type, `tower_cap` (pinnacles, steeple, cupola, pyramid, tile_pyramid, lantern_dome, chhatri_dome, pagoda_finial, copper_pyramid), `dome_colour`, `portico_columns` |
| `ground` | `path`, `plaza` (`{material, colour}`), `lawn` colour, optional `bare` soil colour |
| `vegetation` | `density_per_ha`, `tree_mix` over tree kinds in tools/models/trees.py (weights sum to 1), `species_note` (the real species, for future tree kinds), optional `ivy_share` |
| `atmosphere` | `sky_rgb`, `fog_rgb`, `fog_start`, `fog_end`: same keys as zone.json `atmosphere` |
| `campus` | the builder block read by the campus-fidelity pipeline (docs/UNIVERSITIES.md): single dominant `wall_material`/`wall_colour`, `roof_material`/`roof_colour`, `window_material`, `roof_shape`, `roof_angle`, `default_height_m`, `building_heights_m`, `palette`; generated from the mixes by the content script, so edit the mixes |
| `campus (finish keys)` | also in the builder block: `wall_aliases`/`roof_aliases` (OSM material name -> tile), `flat_roof_material`/`flat_roof_colour` (flat roofs), `material_colours` (colour for an OSM-tagged material other than the main one), `historic_roof_shapes` (`{shape: share}` for untagged low/old buildings, the rest flat; `{flat: 1.0}` keeps old buildings flat), `modern_after` (start year, 1950), `pitched_max_levels` (6), `pitched_max_height_m` (24), `pitched_max_area_m2` (5000), `wall_tone_var` (0.08) / `roof_tone_var` (0.10) per-building tone spread, `trim_colour`, `ground_materials` (lawn, footway, path, plaza, pavers, gravel -> world-set tiles), `wall_mottle` (`{amp, warm, scale_m}`: vertex-colour patchwork on tinted stone walls, e.g. Boston College's puddingstone granite), `roof_dormers` (`{spacing_m, width_m, min_rise_m}`: rows of gabled dormers with sashes along the long eaves of boxy gabled / hipped roofs at near detail, e.g. Harvard's Georgian dorms), `facade_params` (`{<facade class>: {win_w, win_h, spacing, win_frac, cornice, bay}}`: that class's window proportions and level-1 bay tile on this campus), `trees` (species mix replacing the generic templates), `tree_density_per_ha` (canopy groves on lawns/parks plus trees along walks), `tree_cap` |
| `optional` | `parapet`, `dormer_share`, `cupola_share`, `portico`, `arcade`, `eave_overhang_m`, `eave_upturn`, `rooftop_tanks`, `rooftop_plant` |

`tools/campus_config.py` validates the effective `campus` block (builder defaults, then each parent, then the
profile) when a style loads, and a failure names the profile and field: unknown keys, material names outside
`tools/textures/world/materials.yaml`, roof shapes outside flat/gabled/hipped/dome/pyramidal/skillion, colours
PIL cannot parse, tree kinds outside tools/models/trees.py, non-mapping blocks and out-of-range numbers. The
descriptive family blocks above stay free-form.

### Material names

Profiles name materials by what they are. Names that the campus/suburb texture sets do not have yet should fall back to:

| Material | Fallback |
|---|---|
| `brick_buff` | exists in the texture sets |
| `brick_grey` | brick_buff (tinted) |
| `brick_red` | exists in the texture sets |
| `cast_stone` | sandstone_ashlar (tinted) |
| `ceramic_tile` | stucco (tinted) |
| `clay_tile_roof` | exists in the texture sets |
| `concrete` | exists in the texture sets |
| `copper_patina` | untextured colour |
| `fieldstone_random` | ledgestone (tinted) |
| `glass_curtain` | window_casement grid or untextured colour |
| `glazed_tile` | clay_tile_roof (tinted) |
| `lead_grey` | untextured colour |
| `limestone` | sandstone_ashlar (tinted) |
| `membrane_flat` | concrete (tinted) |
| `metal_panel` | concrete (tinted) |
| `painted_wood` | siding_lap (tinted) |
| `portland_stone` | sandstone_ashlar (tinted) |
| `sandstone_ashlar` | exists in the texture sets |
| `shingle_arch` | exists in the texture sets |
| `slate` | shingle_arch (tinted) |
| `standing_seam_metal` | untextured colour |
| `stucco` | exists in the texture sets |
| `timber_cladding` | siding_lap (tinted) |

## Profiles

| Profile | Look | Campuses |
|---|---|---|
| `campus_beaux_arts_buff_brick` | Beaux-Arts / Italian Renaissance revival in buff or red brick with limestone (Carnegie | columbia, cmu |
| `campus_big_ten_brick_limestone` | Big Ten / Midwest land-grant (Michigan, Wisconsin, Purdue, Ohio State, Illinois). | uw-madison, michigan, umass, purdue, uiuc, eiu, ohio-state |
| `campus_british_red_brick_portland_stone` | London institutional (Imperial College, South Kensington). Public, generic profile | imperial |
| `campus_chinese_campus` | Chinese university (Peking University). Public, generic profile (schema: | pku |
| `campus_collegiate_gothic` | American Collegiate Gothic (Princeton, Yale, UChicago, Duke, Toronto colleges). | yale, uoft, northwestern, uchicago, georgetown, cornell, princeton, wellesley, colgate, vt |
| `campus_georgian_red_brick` | Georgian / Colonial Revival red brick (Harvard Yard, Penn, UVA, Northwestern's older | harvard, penn, uva, merrimack, babson |
| `campus_indian_campus` | Indian institutes (BITS Pilani, Manipal, Jadavpur). Public, generic profile (schema: | manipal, bits-pilani, jadavpur |
| `campus_midcentury_modern_concrete` | mid-century / Brutalist concrete and 1960s-70s modern (UCSD, UT Dallas, Waterloo). | utd, ucsb, waterloo, ucsd |
| `campus_neoclassical_limestone` | Neoclassical limestone institute (MIT's Maclaurin buildings and Killian Court; the | mit |
| `campus_pacific_nw` | Pacific Northwest (University of Washington, UBC). Public, generic profile (schema: | uw, ubc |
| `campus_southern_red_brick` | Southern red-brick Neoclassical / Georgian (Georgia, Alabama, South Carolina, LSU's | vanderbilt, alabama, ecu, gatech, south-carolina, uf, uga |
| `campus_spanish_colonial` | Mission Revival / Richardsonian Romanesque / Spanish Colonial (Stanford, UCLA, UCSB's | stanford, berkeley, ucla |
| `campus_texas_limestone_red_tile` | Texas Mediterranean / Spanish Renaissance (UT Austin, Rice, Texas A&M). Public, generic | tamu, ut-austin, rice, lsu |
| `campus_urban_modern` | dense urban campus of 20th/21st-century mid-rise blocks (Northeastern, Georgia Tech's | northeastern |

## Per-campus profiles

`campus_u_<id>.yaml` (`kind: campus_site`) inherits its family profile through `parent` and overrides the builder `campus` block with colours sampled in the Street View/3D reference pass (`tools/cache/ref/campus_sv/<id>/observations.yaml`, not committed). The campus config then names it as `style_profile`. Generated by the content script; sampled values win over the family defaults.

| Campus | Parent | Walls | Roof | Lawn / path |
|---|---|---|---|---|
| alabama | southern_red_brick | brick_red #A4553F | hipped slate_roof #5A5D62 | #5A8A3A / #BDB8AE |
| babson | georgian_red_brick | brick_flemish #9A4E3C | gabled slate_roof #5D6168 |  / #6B6C6E |
| berkeley | spanish_colonial | rusticated_stone #D9D4C8 | hipped clay_tile_roof #A5533A | #5F8A3E / #B3AEA4 |
| bits-pilani | indian_campus | stucco #EDE6D2 | flat   |  / #C9B48E |
| cmu | beaux_arts_buff_brick | brick_buff #C9B48C | flat clay_tile_roof #8F9A96 | #6E8C44 / #9A5C48 |
| colgate | collegiate_gothic | gothic_rubble #7E776C | gabled slate_roof #5F6064 |  / #6E6E6C |
| columbia | beaux_arts_buff_brick | brick_red #8C4E3E | hipped metal_roof #6F9C8E |  / #9A6A58 |
| cornell | collegiate_gothic | gothic_rubble #8C8274 | flat slate_roof #5F5C68 | #6E8A44 / #A9A49A |
| ecu | southern_red_brick | brick_red #9B4A3A | flat clay_tile_roof #B4473A |  / #A0503E |
| eiu | big_ten_brick_limestone | brick_buff #C1A27C | flat slate_roof #56595E |  / #CFCBC2 |
| gatech | southern_red_brick | brick_red #9E4637 | flat slate_roof #545A63 | #7BA04A / #A0503F |
| georgetown | collegiate_gothic | brick_red #8E5040 | gabled slate_roof #5E6878 | #6E8A44 / #8F5A47 |
| harvard | georgian_red_brick | brick_red #9B5745 | gabled slate_roof #5E6572 |  / #8F5848 |
| imperial | british_red_brick_portland_stone | precast_panel #EDEBE4 | flat slate_roof #5E626A |  / #C9C8C3 |
| jadavpur | indian_campus | stucco #ECEAE3 | flat   |  / #6A6966 |
| lsu | texas_limestone_red_tile | stucco #D6BE98 | hipped clay_tile_roof #B4523C |  / #D2CDC2 |
| manipal | indian_campus | rusticated_stone #9E5A40 | flat clay_tile_roof #A84A33 |  / #9C8F84 |
| merrimack | georgian_red_brick | brick_red #93503F | flat shingle_arch #55585C |  / #5F6062 |
| michigan | big_ten_brick_limestone | brick_red #B5603F | flat clay_tile_roof #B5574A | #697747 / #B9B3A8 |
| mit | neoclassical_limestone | limestone_ashlar #C8C1B9 | flat metal_roof #8F9091 | #747C4C / #958467 |
| northeastern | urban_modern | brick_buff #D9D9D4 | flat   | #6E8A44 / #9A5A4A |
| northwestern | collegiate_gothic | gothic_rubble #C6B596 | flat slate_roof #6A8C8E |  / #B0ABA2 |
| ohio-state | big_ten_brick_limestone | brick_red #9A4A3A | flat clay_tile_roof #B24A3C |  / #A2543F |
| penn | georgian_red_brick | brick_red #94503F | flat slate_roof #5E6266 |  / #9A5544 |
| pku | chinese_campus | concrete #D3C6AE | flat clay_tile_roof #5E6266 |  / #8F8E8A |
| princeton | collegiate_gothic | gothic_rubble #9E937F | gabled slate_roof #717E76 |  / #7A7873 |
| purdue | big_ten_brick_limestone | brick_red #9C4A35 | hipped clay_tile_roof #B5473A |  / #D6D2C8 |
| rice | texas_limestone_red_tile | brick_buff #D29A7E | hipped clay_tile_roof #B85A48 |  / #B98068 |
| south-carolina | southern_red_brick | brick_red #9A4B3A | flat slate_roof #4E535A |  / #A35847 |
| tamu | texas_limestone_red_tile | brick_buff #C9B48E | flat clay_tile_roof #8F5A48 | #887B39 / #B7AD9D |
| ubc | pacific_nw | concrete #C8C6C0 | flat   |  / #B4AEA5 |
| uchicago | collegiate_gothic | limestone_ashlar #D8D1C1 | gabled clay_tile_roof #C2776D | #6E8B45 / #BDB7AC |
| ucla | spanish_colonial | brick_red #A8553C | flat clay_tile_roof #B35C3E | #6F7D4B / #C5BDB2 |
| ucsb | midcentury_modern_concrete | stucco #E4D3BA | flat clay_tile_roof #B4664E |  / #6E6C6A |
| ucsd | midcentury_modern_concrete | concrete_board #BDB6AA | flat clay_tile_roof #A5503A | #6F9B3E / #D3CCC0 |
| uf | southern_red_brick | brick_red #A8513B | gabled clay_tile_roof #C55A3E |  / #D3CEC3 |
| uga | southern_red_brick | brick_red #A85A44 | flat metal_roof #7D8E9E |  / #A2614C |
| uiuc | big_ten_brick_limestone | brick_red #8E3F32 | hipped slate_roof #5E6670 |  / #D4D0C6 |
| umass | big_ten_brick_limestone | brick_red #9C5440 | flat slate_roof #4F5258 | #757357 / #BAB5AA |
| uoft | collegiate_gothic | sandstone_ashlar #CBBD9C | flat slate_roof #6D7556 |  / #A8A296 |
| ut-austin | texas_limestone_red_tile | limestone_ashlar #E3D6BC | hipped clay_tile_roof #B8513A |  / #D8CFBE |
| utd | midcentury_modern_concrete | brick_buff #8D7F6B | flat shingle_arch #6F6255 |  / #C9C3B8 |
| uva | georgian_red_brick | brick_flemish #A4553F | gabled slate_roof #8F8E8C | #989B53 / #BA8274 |
| uw-madison | big_ten_brick_limestone | sandstone_ashlar #C4B494 | flat clay_tile_roof #B4583F | #5D7B40 / #C9C3B6 |
| uw | pacific_nw | gothic_rubble #A9563E | flat slate_roof #7E8A8A |  / #A86C56 |
| vanderbilt | southern_red_brick | brick_red #94564A | gabled slate_roof #6B6878 | #7E9A4E / #9A5E4C |
| vt | collegiate_gothic | gothic_rubble #8E8A84 | gabled slate_roof #4F5866 | #73A04A / #6F6F6E |
| waterloo | midcentury_modern_concrete | brick_buff #C9B18A | flat   | #A19968 / #D1C6C0 |
| wellesley | collegiate_gothic | gothic_rubble #9B5A45 | gabled slate_roof #5E6670 | #6F7B41 / #5E5E66 |
| yale | collegiate_gothic | gothic_rubble #A8977E | gabled slate_roof #5D6268 |  / #CCC8C9 |

## Landmark picks

Centre = the iconic core used as the zone origin (moved from the catalogue point where that was off-core). `w` = OSM way, `r` = relation; *pending* = not yet matched.

| Campus | Profile | Centre, radius | Landmarks (type, OSM id) |
|---|---|---|---|
| Stanford University | spanish_colonial | 37.4275, -122.1697; 1000 m | Hoover Tower (bell_tower, w232805688); Memorial Church (chapel, w836474103); Main Quad (collegiate_gothic_quad, r35820) |
| MIT | neoclassical_limestone | 42.3594, -71.0925; 900 m | Great Dome (dome, w479313188); Building 10 (Maclaurin) (classical_portico, w32517642); Building 7 (Rogers) (classical_portico, w32517230); Stata Center (32) (modern_glass_box, w27078002); Green Building (54) (modern_glass_box, w24493983) |
| UC Berkeley | spanish_colonial | 37.8722, -122.2595; 1000 m | Sather Tower (the Campanile) (bell_tower, w24024507); Doe Memorial Library (classical_portico, r21101411); Wheeler Hall (classical_portico, w1410826203); South Hall (chapel, w24024509); California Memorial Stadium (stadium_bowl, w24025053) |
| Yale University | collegiate_gothic | 41.3098, -72.9285; 900 m | Harkness Tower (gothic_tower, w800042604); Sterling Memorial Library (chapel, r2840329); Beinecke Library (modern_glass_box, w114134159); Battell Chapel (chapel, w139753873); Old Campus (collegiate_gothic_quad, w211737531) |
| Columbia University | beaux_arts_buff_brick | 40.8077, -73.9621; 700 m | Low Memorial Library (dome, w274995757); Butler Library (classical_portico, w274995721); St. Paul's Chapel (chapel, w274995768); Hamilton Hall (classical_portico, r10036618) |
| Vanderbilt University | southern_red_brick | 36.1470, -86.8030; 800 m | Kirkland Hall (clock_tower, w544397715); Furman Hall (collegiate_gothic_quad, w261715434); Benson Science Hall (classical_portico, w544413708); FirstBank Stadium (stadium_bowl, w187083446) |
| UT Dallas | midcentury_modern_concrete | 32.9868, -96.7495; 800 m | Eugene McDermott Library (modern_glass_box, w221317443); Edith O'Donnell ATEC Building (modern_glass_box, w243352628); Student Union (modern_glass_box, w470346956); Founders Building (modern_glass_box, w598197630) |
| Harvard University | georgian_red_brick | 42.3744, -71.1167; 800 m | Memorial Church (chapel, w29789985); Widener Library (classical_portico, w29725638); Memorial Hall tower (clock_tower, w1334154153); Massachusetts Hall (chapel, w29938509) |
| University of Toronto | collegiate_gothic | 43.6625, -79.3955; 700 m | University College (gothic_tower, w8032167); Soldiers' Tower (gothic_tower, w28822997); Convocation Hall (dome, w1013942077); Hart House (collegiate_gothic_quad, r1989); Robarts Library (modern_glass_box, w7991747) |
| Northwestern University | collegiate_gothic | 42.0530, -87.6755; 800 m | University Hall (gothic_tower, w33908928); Deering Library (chapel, w214618504); Alice Millar Chapel (chapel, w42703716) |
| University of Chicago | collegiate_gothic | 41.7890, -87.5995; 800 m | Rockefeller Memorial Chapel (chapel, w150457349); Harper Memorial Library (collegiate_gothic_quad, w156128082); Mitchell Tower (gothic_tower, w1228219576); Cobb Hall (collegiate_gothic_quad, w156343655); Bond Chapel (chapel, w151173255) |
| Georgetown University | collegiate_gothic | 38.9076, -77.0727; 700 m | Healy Hall (gothic_tower, pending); Dahlgren Chapel of the Sacred Heart (chapel, pending); Copley Hall (collegiate_gothic_quad, pending); Lauinger Library (modern_glass_box, pending) |
| University of Pennsylvania | georgian_red_brick | 39.9515, -75.1940; 800 m | College Hall (collegiate_gothic_quad, w51367353); Irvine Auditorium (gothic_tower, w51469206); Memorial Tower (The Quad) (gothic_tower, w320602388); Houston Hall (collegiate_gothic_quad, w51469194); Franklin Field (stadium_bowl, w665447049) |
| Northeastern University | urban_modern | 42.3398, -71.0892; 700 m | Ell Hall (classical_portico, w88150272); Snell Library (modern_glass_box, w29566437); Interdisciplinary Science and Engineering Complex (modern_glass_box, w604056696); Matthews Arena (stadium_bowl, pending) |
| Cornell University | collegiate_gothic | 42.4482, -76.4840; 900 m | McGraw Tower (clock_tower, w310881323); Uris Library (collegiate_gothic_quad, w321746495); Sage Chapel (chapel, r5670295); Goldwin Smith Hall (classical_portico, w107869114); Willard Straight Hall (collegiate_gothic_quad, w310881325) |
| Princeton University | collegiate_gothic | 40.3478, -74.6590; 1000 m | Nassau Hall (bell_tower, w27341267); Blair Hall (Blair Arch) (gothic_tower, w40719672); Princeton University Chapel (chapel, w27341319); Cleveland Tower (Old Graduate College) (gothic_tower, r34377); East Pyne Hall (collegiate_gothic_quad, r34660) |
| Carnegie Mellon University | beaux_arts_buff_brick | 40.4430, -79.9440; 900 m | Hamerschlag Hall (dome, w27551077); Baker Hall (collegiate_gothic_quad, w27590907); Hunt Library (modern_glass_box, w27574204); Cathedral of Learning (Pitt) (gothic_tower, w30678664) |
| University of Wisconsin–Madison | big_ten_brick_limestone | 43.0755, -89.4020; 900 m | Bascom Hall (dome, r17672451); Carillon Tower (bell_tower, w158973590); Science Hall (gothic_tower, w37723611); Camp Randall Stadium (stadium_bowl, w1542809955) |
| UC Santa Barbara | midcentury_modern_concrete | 34.4127, -119.8475; 900 m | Storke Tower (bell_tower, w221236165); Davidson Library (modern_glass_box, w355809608); University Center (modern_glass_box, w221234882); Campbell Hall (dome, w221241233) |
| University of Michigan | big_ten_brick_limestone | 42.2770, -83.7382; 900 m | Burton Memorial Tower (clock_tower, w193357102); Law Quadrangle (Hutchins Hall) (collegiate_gothic_quad, w154203693); Hatcher Graduate Library (classical_portico, w99883675); Hill Auditorium (classical_portico, w154203557) |
| UCLA | spanish_colonial | 34.0722, -118.4420; 900 m | Royce Hall (bell_tower, w422876632); Powell Library (dome, w422876626); Kerckhoff Hall (collegiate_gothic_quad, w422876581); Pauley Pavilion (stadium_bowl, w422876622) |
| Wellesley College | collegiate_gothic | 42.2930, -71.3060; 800 m | Green Hall (Galen Stone Tower) (gothic_tower, w43360023); Houghton Chapel (chapel, w43360046); Tower Court (collegiate_gothic_quad, w43360026); Clapp Library (modern_glass_box, w43360037) |
| Texas A&M University | texas_limestone_red_tile | 30.6154, -96.3414; 1000 m | Academic Building (dome, w86199626); Albritton Bell Tower (bell_tower, w45827879); Kyle Field (stadium_bowl, r8117457); Memorial Student Center (modern_glass_box, r2083295); Rudder Tower (modern_glass_box, w260795121) |
| University of Virginia | georgian_red_brick | 38.0345, -78.5040; 800 m | The Rotunda (dome, r4809573); The Lawn (collegiate_gothic_quad, w339379987); Old Cabell Hall (classical_portico, w339366928); University Chapel (chapel, w44528532) |
| UMass Amherst | big_ten_brick_limestone | 42.3888, -72.5285; 900 m | W.E.B. Du Bois Library (modern_glass_box, r4054634); Old Chapel (chapel, w147156753); Lederle Graduate Research Tower (modern_glass_box, w122196717); Mullins Center (stadium_bowl, w30698363) |
| University of Waterloo | midcentury_modern_concrete | 43.4705, -80.5430; 900 m | Dana Porter Library (modern_glass_box, w43250626); Mathematics & Computer (modern_glass_box, w43250630); Quantum-Nano Centre (modern_glass_box, w182091547); Davis Centre (modern_glass_box, r3776384) |
| UC San Diego | midcentury_modern_concrete | 32.8800, -117.2375; 900 m | Geisel Library (modern_glass_box, w159385495); Price Center (modern_glass_box, w31819709); Mandeville Center (modern_glass_box, w31816297); Galbraith Hall (Revelle) (modern_glass_box, w31842038) |
| Purdue University | big_ten_brick_limestone | 40.4265, -86.9145; 900 m | Purdue Bell Tower (bell_tower, w301837711); Hovde Hall (bell_tower, w75498146); Purdue Memorial Union (gothic_tower, w117146490) |
| University of Illinois Urbana-Champaign | big_ten_brick_limestone | 40.1075, -88.2272; 900 m | Foellinger Auditorium (dome, w49898803); Illini Union (bell_tower, w137475374); Altgeld Hall (gothic_tower, w220347991) |
| Manipal Institute of Technology | indian_campus | 13.3525, 74.7928; 800 m | MIT Academic Block 5 (modern_glass_box, pending); MIT Library (modern_glass_box, pending); Innovation Centre (modern_glass_box, pending) |
| Colgate University | collegiate_gothic | 42.8176, -75.5366; 800 m | Colgate Memorial Chapel (chapel, w184871532); Lawrence Hall (collegiate_gothic_quad, w184871530); Lathrop Hall (collegiate_gothic_quad, w184871525); Case-Geyer Library (modern_glass_box, w256719117) |
| Imperial College London | british_red_brick_portland_stone | 51.4985, -0.1755; 800 m | Queen's Tower (bell_tower, w788526940); Royal Albert Hall (dome, w372860405); Natural History Museum (gothic_tower, w24436446) |
| University of Alabama | southern_red_brick | 33.2104, -87.5459; 900 m | Denny Chimes (bell_tower, w440069743); Amelia Gayle Gorgas Library (classical_portico, w130596789); Bryant-Denny Stadium (stadium_bowl, w89748161); President's Mansion (classical_portico, w260951101) |
| East Carolina University | southern_red_brick | 35.6070, -77.3660; 800 m | The Cupola (bell_tower, w267463522); Wright Auditorium (classical_portico, w253124610); Joyner Library (modern_glass_box, r8481198) |
| Georgia Tech | southern_red_brick | 33.7735, -84.3955; 900 m | Tech Tower (Lettie Pate Whitehead Evans Administration Building) (clock_tower, w28951319); Bobby Dodd Stadium (stadium_bowl, w618966004); Clough Undergraduate Learning Commons (modern_glass_box, r3178622) |
| BITS Pilani | indian_campus | 28.3630, 75.5875; 900 m | Main Building (FD-2 & FD-3) (clock_tower, r5372463); Saraswati Temple (Birla Mandir) (chapel, w336073002); FD-1 (collegiate_gothic_quad, r5372513) |
| UT Austin | texas_limestone_red_tile | 30.2861, -97.7394; 900 m | Main Building (UT Tower) (clock_tower, w27397894); Battle Hall (classical_portico, w126148593); Darrell K Royal-Texas Memorial Stadium (stadium_bowl, r1639372); Texas Union (collegiate_gothic_quad, w38607786) |
| Virginia Tech | collegiate_gothic | 37.2272, -80.4222; 900 m | Burruss Hall (gothic_tower, r1074686); War Memorial Hall / Chapel (chapel, w32954440); Lane Stadium (stadium_bowl, w126711097); Torgersen Hall (collegiate_gothic_quad, r1074689) |
| Merrimack College | georgian_red_brick | 42.6695, -71.1240; 700 m | Collegiate Church of Christ the Teacher (chapel, w214843825); McQuade Library (modern_glass_box, w214843069); Sakowich Campus Center (modern_glass_box, w211821265) |
| University of South Carolina | southern_red_brick | 33.9984, -81.0280; 800 m | McKissick Museum (dome, w329014211); South Caroliniana Library (classical_portico, w108351420); Rutledge College (Rutledge Chapel) (chapel, w329014215); Thomas Cooper Library (modern_glass_box, w294236416) |
| Eastern Illinois University | big_ten_brick_limestone | 39.4825, -88.1755; 700 m | Old Main (Livingston C. Lord Administration Building) (gothic_tower, w191757790); Booth Library (modern_glass_box, w191628781); O'Brien Field (stadium_bowl, w190537864) |
| Babson College | georgian_red_brick | 42.2990, -71.2655; 700 m | Tomasso Hall (classical_portico, w42650823); Horn Library (modern_glass_box, w42650814); Olin Hall (modern_glass_box, w42650815) |
| Jadavpur University | indian_campus | 22.4989, 88.3714; 700 m | Aurobindo Bhavan (classical_portico, pending); Central Library (modern_glass_box, pending); Gandhi Bhavan (modern_glass_box, pending) |
| Rice University | texas_limestone_red_tile | 29.7186, -95.3998; 800 m | Lovett Hall (classical_portico, w44896261); Fondren Library (collegiate_gothic_quad, w45191237); Herzstein Hall (collegiate_gothic_quad, r21261250); Rice Stadium (stadium_bowl, w44885334) |
| Ohio State University | big_ten_brick_limestone | 40.0000, -83.0135; 900 m | Orton Hall (gothic_tower, w140338936); Thompson Library (classical_portico, w30172308); University Hall (gothic_tower, w50058180); Ohio Stadium (stadium_bowl, w119153498) |
| University of Florida | southern_red_brick | 29.6490, -82.3430; 900 m | Century Tower (bell_tower, w150860043); University Auditorium (chapel, w154223635); Ben Hill Griffin Stadium (stadium_bowl, w45719890); Smathers Library (Library East) (collegiate_gothic_quad, w154223625) |
| Louisiana State University | texas_limestone_red_tile | 30.4140, -91.1800; 900 m | Memorial Tower (clock_tower, w155026538); Tiger Stadium (stadium_bowl, w515632965); Middleton Library (collegiate_gothic_quad, w155026562); Hill Memorial Library (classical_portico, w155026537) |
| University of Washington | pacific_nw | 47.6560, -122.3090; 900 m | Suzzallo Library (chapel, r2955450); Denny Hall (gothic_tower, w30861157); Husky Stadium (stadium_bowl, r5636648); Savery Hall (The Quad) (collegiate_gothic_quad, w26447622) |
| University of Georgia | southern_red_brick | 33.9555, -83.3745; 900 m | The Chapel (classical_portico, w41377544); Sanford Stadium (stadium_bowl, w598413258); Peabody Hall (classical_portico, w41377555) |
| University of British Columbia | pacific_nw | 49.2670, -123.2525; 900 m | Irving K. Barber Learning Centre (chapel, w27318163); Ladner Clock Tower (clock_tower, w385362501); Chan Centre for the Performing Arts (modern_glass_box, r6769649); AMS Student Nest (modern_glass_box, w391516812) |
| Peking University | chinese_campus | 39.9925, 116.3020; 900 m | Boya Pagoda (pagoda, w240825562); West Gate (Ximen) (pagoda, w226703926); Peking University Library (pagoda, r3249649); Administration Building (Bei Gong Lou) (pagoda, w240832216) |

## Visual spot-checks

Colours and shapes were checked against Google Maps 3D at MIT, Harvard, Princeton, Berkeley, UT Austin, Imperial, Yale, UCLA, UVA, Michigan, UW and Peking. Findings that changed picks: Berkeley's Beaux-Arts halls have red tile roofs (moved to the red-tile profile); MIT's core is pale limestone with white membrane roofs (own neoclassical profile); LSU is Italian Renaissance stucco and red tile (Texas profile, not Southern brick); several catalogue points sit off the core (Yale, Texas A&M, Ohio State, UF, UGA, UW, UBC, Alabama) and their configs move the centre.

## Simulator references (stanfordsimulator.com/world)

The other campus simulators linked from the world map were viewed as visual references only (nothing copied: no code, models or textures). The look they confirm, and what it changed here:

- MIT (Killian Court): grey limestone colonnades, irrigated green lawn, broadleaf canopy. Lawn is `grass_lush`; walls `limestone_ashlar`.
- Harvard (Tercentenary Theatre): deep red brick with white trim, grey asphalt Yard walks edged in brick, dense elm canopy. `path: asphalt`, brick sidewalks, `shade_lean` elms.
- Princeton (Blair Arch): grey-brown rubble Collegiate Gothic, slate roofs, red chimneys. `gothic_rubble`, `slate_roof`, bluestone walks.
- Berkeley (Sproul Plaza): red brick-paver plaza, white granite Beaux-Arts halls, some red tile, London planes and oaks. `plaza: brick_paving`, green lawn.
- UT Austin (Main Mall): cream limestone with red tile hip roofs and green turf under live oaks. `grass_tropical` lawn (not the Stanford gold).
- Imperial (Queen's Lawn): Portland stone and red brick heritage, grey glass/concrete moderns, grey York-stone flags, London planes. `bluestone_flags` paving.

Campuses with no Street View observations yet (UCLA, Texas A&M, LSU, Michigan, UMass, UBC, UW, UCSB, UF, UGA, UVA, Waterloo, Wellesley, Peking) have hand-authored `campus_u_<id>` site profiles from published facts, so no two campuses share a family default. Sandstone with red tile is used only where it is real (Stanford; UW-Madison and Toronto sandstone come from their own observations, with different roofs, lawns and trees).


## Street-level facades (`tools/campus_facade.py`)

Each campus building gets a facade class from its profile family (`campus_facade.FAMILY_CLASS`, or a style's
`facade_class`), refined by its wall material: glass is `curtain`, board-marked concrete `brutalist`, brick on a
Gothic campus `georgian`, ashlar on a Georgian campus `beaux_arts`. The class sets the window size and rhythm, the
trim and base tiles, and the near-only extras built from cheap geometry standing at least 0.12 m proud of the wall
(PSP depth, ZNEAR 0.5):

| class | windows (w x h, spacing m) | extras (level 3) |
|---|---|---|
| gothic | 1.1 x 2.2, 3.3 | drip course over the first row, sloped buttresses on alternate piers, crenellated parapet and pinnacles on flat roofs and towers, pointed-head doors |
| georgian | 1.1 x 1.95, 3.1 | white trim, cornice band, stone lintels on the first four rows, pedimented doors, portico (4 or 6 columns) on large named halls |
| beaux_arts | 1.3 x 2.35, 3.7 | rusticated base below a string course, frieze and a heavy cornice 0.65 m proud, pilasters by the door, portico |
| modern | ribbons | coping, glass doors with a canopy |
| brutalist | 1.8 x 1.7, 3.4 | windows set 0.5 m back in deep reveals, fascia |
| curtain | glass wall | coping and base band |

Doors face the nearest path. In order of preference that is an OSM `entrance` node within 2.5 m of the outline, then
the end of a walkway within 3 m, then the nearest walk or road within 45 m (`EntranceIndex`). A building gets at most
three doors, at least 8 m apart. A classical main entrance is centred on its wall. Steps follow the terrain.

Facade levels: 3 = individual windows + extras, 2 = individual windows, 1 = one bay-tiled quad per wall (below),
0 = plinth and cornice. The campus budget fit lowers 3 to 2 first, then 2 to 1, and so on (`build_zone.enforce_budget`).

Bay tiles (`tools/textures/make_facade_tiles.py`, set `campus_facades`, ids 41-45: `bay_gothic`, `bay_georgian`,
`bay_classical`, `bay_modern`, `bay_brutalist`; id 59 `bay_gothic_tracery`, a tall pointed lancet with a mullion and
Y-tracery, which a campus opts into with `facade_params: {gothic: {bay: bay_gothic_tracery}}`: Boston College, Yale,
Princeton, Duke, UChicago, Cornell, Georgetown, Penn, WashU, Notre Dame). Swapping a bay tile costs no triangles, and zones that don't reference an id never load it. At level 1 a wall is plinth + one textured quad + cornice. The quad's
uv repeats once per window bay (spacing) and once per storey, so a wall of many windows costs 2 triangles. The tiles
are tinted greyscale with `mean_rgb` set to the masonry grey, so the masonry matches the plain wall tile. At night the
lit panes sit where the tile draws its windows.

Wall tile id 60 `marble_panel` (`tools/textures/make_campus_tiles.py`, set `campus_styles`): Georgia marble slab facing
for Emory's Quadrangle, ~1 m slabs in 0.75 m courses, a patchwork of pink, white and grey stones at tile_m 3.0. It is a
tinted stone wall (`campus_facade.STONE`), picked as `wall_material: marble_panel`. It reads on near walls and
landmark bodies; level-1 bay quads keep their bay tile.

Stanford tiles (`tools/textures/make_ocm_tiles.py`, set `stanford_ocm`, ids 46-58 with 48, 49 and 55 free). They're cut
from the Stanford Open Campus Map's own building textures (DbCL 1.0, credit in `tools/textures/stanford_ocm/ATTRIBUTION.txt`):
- Main Quad sandstone and rock-faced ashlar, the arcade walk tiles;
- MemChu stone and roof tile, and the facade mosaic as two per-quad 128x64 8-bit tiles (gable, loggia);
- Green Library buff brick and rubble;
- the campus red clay field.

Each repeat is sized from the GLB's own UV density. The dataset's normal map is baked into the albedo as low-left
Lambert relief, because the PSP can't light it per texel. Three hooks use them:
- `ocm_material(gltf name, srgb)` (`tools/stanford_ocm_materials.py`): the dataset importers;
- `campus_tex(hero=...)` with the zone's `hero_materials`: the hand-model Quad, MemChu and Hoover;
- the zone's `material_remap`: swaps tiles zone-wide in `split_tex` (Stanford: sandstone_ashlar and clay_tile_roof
  become the dataset's).

`split_tex` leaves a triangle plain when it spans more than 120 repeats, which is the PNCK int16 UV range; the build
log counts these per material.

Party walls (`build_zone.party_walls`, `zone_buildings.visible_pieces`): a wall stretch whose outside lies within a
neighbouring building is dropped. The neighbour must be grounded (or start no higher) and reach the wall's eave
(within 0.3 m). Probes at 0.06 and 0.25 m catch both slivers and slightly misaligned outlines. The far stand-ins drop
the same walls (`hidden_wall_mask`), as does the facade of an arcade on a party wall. Stadium bowls are hollow, so
they cover only walls on their own outline. Footprints are first cleaned of zero-width spikes and slits
(`clean_footprint`). Either problem draws two coincident opposite faces, which z-fight in the 16-bit depth buffer.

Street detail (`campus_ground.street_detail`, hot areas only, all props, so the budget fit trims them):
- lamps every 28 m along busy footways (skipped within 14 m of a mapped lamp), styled per class (`LAMP_STYLES`);
- 0.62 m hedges on both sides at 45% of the stations;
- 0.14 m kerbs along the road edges.

The far ground gets a broad 70 / 180 m light and hue drift. The 32 m far terrain samples a box-filtered landcover, not a point sample, so
lawn/dirt edges don't alias into diagonals.

Budget: `fit_campus_chunks` fits every chunk at 60 bytes per near triangle. A refit then hands the measured slack to
the trimmed chunks. Before it does, it reserves the night overlays the encoder adds later (`night_bytes`: lamp heads
and window panes in the spare cap, lit pools, landmark floodlights and windows) plus a 1.5% margin.
