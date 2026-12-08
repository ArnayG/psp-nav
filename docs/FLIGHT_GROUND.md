# Flight ground

The global PNWM fill defines the flight shoreline, including major lakes. The
renderer samples land cover when decoding the triangles, blends the palette at
shared vertices, and caches the resulting mesh. Shrublands and bare land use
warm ochre and sand, forests use dark green, and cropland uses several muted
greens to suggest large patches. In the absence of a raster sample, broad
regional tints cover areas such as the Great Basin, Corn Belt and Greenland
ice sheet.

The daylight model supplies the ground's RGB multiplier and the city-light
fade. Natural Earth city positions are projected on the ground and drawn as
small amber quads, with size based on population. The light pass skips daytime
and submits all visible dots in a single draw. Cached land and transient ocean
geometry share the same multiplier and fog. The plane dims too, but only
three fifths as much, so it stays readable at night. The city pass rejects
cities more than 115 units away along x or z before projecting any, so its
1,024 entries cost little when most of the world is out of range.

## Rebuild the flight assets

`python tools/build_world.py` builds the global PNWM basemap and two optional
files alongside it. Use `--flight-data-only` to keep an existing `world.bin`, or
`--basemap-only` to build just the geometry. `--cache` selects a source cache
directory and defaults to `tools/cache/naturalearth/`.

- `biomes.bin` uses the 2012 NASA/USGS MODIS MCD12C1 Majority Land Cover Type 1
  (IGBP) raster. The baker requests a single-band WGS84 export from Esri's MODIS
  image service and caches it as `MCD12C1-2012-igbp.tif`. It chooses the most
  common grouped land class in each 1° cell, excluding water and nodata.
  Forest wins from 4/5 of the leading class's votes, since canopy reads darkest
  from the air: the Colorado Rockies (~47 % forest over steppe valleys) stay
  green instead of turning into Great Plains tan. [NASA MODIS land cover](https://modis-land.gsfc.nasa.gov/landcover.html), [MODIS image service](https://sampleserver6.arcgisonline.com/arcgis/rest/services/ScientificData/MODIS_Landcover/ImageServer)
- `places.bin` uses the public-domain Natural Earth 1:50m Populated Places
  (Simple) GeoJSON (1:110m has only 14 places in the contiguous US, too few
  for a night flight). The cache filename is
  `ne_50m_populated_places_simple.geojson`. Coordinates are quantized to
  1/128° and stored with one of three population sizes. The bake caps the
  list at 1,024 cities by population. [Natural Earth source](https://github.com/nvkelso/natural-earth-vector/blob/master/geojson/ne_50m_populated_places_simple.geojson)

The Memory Stick installer copies both files when present. The renderer also
supports existing PNWM-only installs. The two flight asset files are separate
from the PNWM geometry.
