#!/usr/bin/env python3
"""Generate an interactive Leaflet map of the AusPIX DGGS over Australia."""

import argparse
import json
from collections import deque
from pathlib import Path

import shapefile

from auspixdggs.auspixengine.dggs import RHEALPixDGGS


REGION_BOUNDS = (112, -44, 154, -10)
RESOLUTIONS = range(2, 5)
DEFAULT_RESOLUTION = 4
WGS84_PRJ = (
    'GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",'
    'SPHEROID["WGS_1984",6378137.0,298.257223563]],'
    'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]'
)


def cells_as_geojson(rdggs, resolution):
    features = []
    seen = set()
    west, south, east, north = REGION_BOUNDS
    start = rdggs.cell_from_point(
        resolution, ((west + east) / 2, (south + north) / 2), plane=False
    )
    pending = deque([start])

    while pending:
        cell = pending.popleft()
        cell_id = str(cell)
        if cell_id in seen:
            continue
        seen.add(cell_id)

        boundary = cell.boundary(n=3, plane=False)
        longitudes, latitudes = zip(*boundary)
        if (
            max(longitudes) < west
            or min(longitudes) > east
            or max(latitudes) < south
            or min(latitudes) > north
        ):
            continue

        ring = [[longitude, latitude] for longitude, latitude in boundary]
        ring.append(ring[0])
        features.append({
            "type": "Feature",
            "properties": {
                "cell_id": cell_id,
                "resolution": resolution,
            },
            "geometry": {
                "type": "Polygon",
                "coordinates": [ring],
            },
        })
        pending.extend(cell.neighbors(plane=False).values())

    return {"type": "FeatureCollection", "features": features}


def render_html(grid_data, output_path):
    embedded_data = json.dumps(grid_data, separators=(",", ":"))
    resolution_options = "\n".join(
        f'<option value="{resolution}"'
        f'{" selected" if resolution == DEFAULT_RESOLUTION else ""}>'
        f'Level {resolution}</option>'
        for resolution in RESOLUTIONS
    )
    html = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>AusPIX DGGS interactive map</title>
  <link rel="stylesheet"
        href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
  <style>
    html, body { height: 100%; margin: 0; font-family: sans-serif; }
    header { height: 58px; box-sizing: border-box; padding: 10px 16px; }
    h1 { display: inline; margin: 0; font-size: 20px; }
    header span { margin-left: 12px; color: #555; font-size: 14px; }
    #map { height: calc(100% - 58px); }
    .map-controls {
      position: absolute; z-index: 1000; top: 72px; right: 12px;
      padding: 10px; background: white; border-radius: 4px;
      box-shadow: 0 1px 5px #666; font-size: 14px;
    }
    .map-controls label { display: block; margin-bottom: 8px; }
    .map-controls button, .map-controls select { font: inherit; }
  </style>
</head>
<body>
  <header>
    <h1>AusPIX DGGS</h1>
    <span>Pan or use the mouse wheel and +/- controls to zoom.</span>
  </header>
  <div id="map" aria-label="Interactive AusPIX DGGS map of Australia"></div>
  <div class="map-controls">
    <label for="resolution">Grid detail
      <select id="resolution">__RESOLUTION_OPTIONS__</select>
    </label>
    <button id="fit-australia" type="button">Fit Australia</button>
  </div>
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <script>
    const grids = __GRID_DATA__;
    const map = L.map('map').setView([-27, 134], 4);
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '&copy; OpenStreetMap contributors'
    }).addTo(map);

    const australiaBounds = [[-44, 112], [-10, 154]];
    let activeLayer;
    const resolutionSelect = document.getElementById('resolution');

    function showResolution(resolution) {
      if (activeLayer) map.removeLayer(activeLayer);
      activeLayer = L.geoJSON(grids[resolution], {
        style: {
          color: '#155e75',
          weight: 1,
          fillColor: '#22a6b3',
          fillOpacity: 0.12
        },
        onEachFeature: (feature, layer) => {
          const id = L.Util.escapeHTML(feature.properties.cell_id);
          layer.bindPopup(
            '<strong>AusPIX cell:</strong> ' + id +
            '<br><strong>DGGS level:</strong> ' +
            feature.properties.resolution
          );
        }
      }).addTo(map);
    }

    resolutionSelect.addEventListener('change', () => {
      showResolution(resolutionSelect.value);
    });
    document.getElementById('fit-australia').addEventListener('click', () => {
      map.fitBounds(australiaBounds);
    });
    showResolution(resolutionSelect.value);
  </script>
</body>
</html>
"""
    html = html.replace("__RESOLUTION_OPTIONS__", resolution_options)
    html = html.replace("__GRID_DATA__", embedded_data)
    output_path.write_text(html, encoding="utf-8")


def write_shapefiles(grid_data, output_directory):
    output_directory.mkdir(parents=True, exist_ok=True)
    for resolution, collection in grid_data.items():
        stem = output_directory / f"auspix_level_{resolution}"
        with shapefile.Writer(str(stem), shapeType=shapefile.POLYGON) as writer:
            writer.field("CELL_ID", "C", size=32)
            writer.field("LEVEL", "N", size=2, decimal=0)
            for feature in collection["features"]:
                writer.poly(feature["geometry"]["coordinates"])
                writer.record(
                    feature["properties"]["cell_id"],
                    feature["properties"]["resolution"],
                )
        stem.with_suffix(".prj").write_text(WGS84_PRJ, encoding="utf-8")

    resolutions = sorted(grid_data)
    finest_resolution = resolutions[-1]
    ids_by_level = {
        resolution: {
            feature["properties"]["cell_id"]
            for feature in grid_data[resolution]["features"]
        }
        for resolution in resolutions
    }
    combined_stem = output_directory / "auspix_australia"
    with shapefile.Writer(
        str(combined_stem), shapeType=shapefile.POLYGON
    ) as writer:
        for resolution in resolutions:
            writer.field(f"LEVEL_{resolution}_ID", "C", size=32)

        for feature in grid_data[finest_resolution]["features"]:
            cell_id = feature["properties"]["cell_id"]
            ancestor_ids = [
                cell_id[:resolution + 1] for resolution in resolutions
            ]
            if any(
                ancestor_id not in ids_by_level[resolution]
                for resolution, ancestor_id in zip(resolutions, ancestor_ids)
            ):
                raise ValueError(f"Missing parent cell for DGGS cell {cell_id}")
            writer.poly(feature["geometry"]["coordinates"])
            writer.record(*ancestor_ids)

    combined_stem.with_suffix(".prj").write_text(WGS84_PRJ, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("auspix_interactive_map.html"),
        help="HTML file to create (default: auspix_interactive_map.html)",
    )
    parser.add_argument(
        "--shapefile-directory",
        type=Path,
        help="also export one WGS 84 shapefile per grid level to this directory",
    )
    args = parser.parse_args()

    rdggs = RHEALPixDGGS()
    grids = {
        resolution: cells_as_geojson(rdggs, resolution)
        for resolution in RESOLUTIONS
    }
    render_html(grids, args.output)
    if args.shapefile_directory:
        write_shapefiles(grids, args.shapefile_directory)

    counts = ", ".join(
        f"level {resolution}: {len(grid['features'])} cells"
        for resolution, grid in grids.items()
    )
    print(f"Created {args.output} ({counts})")
    if args.shapefile_directory:
        print(
            "Created per-level and combined WGS 84 shapefiles in "
            f"{args.shapefile_directory}"
        )


if __name__ == "__main__":
    main()
