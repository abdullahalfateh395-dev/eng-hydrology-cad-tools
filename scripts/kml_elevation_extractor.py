#!/usr/bin/env python3
"""Parse KML placemarks/paths/polygons and export structured CSV coordinates.

Pure Python standard-library utility that extracts WGS84 (longitude, latitude,
elevation) vertices from KML Point, LineString, and Polygon geometries,
optionally projects them to WGS84 UTM (Easting, Northing, Zone), and computes
cumulative path chainage and planar polygon area.
"""

from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
from typing import Dict, List, Tuple


# WGS84 ellipsoid constants
_WGS84_A = 6378137.0
_WGS84_F = 1.0 / 298.257223563
_WGS84_E2 = 2.0 * _WGS84_F - _WGS84_F * _WGS84_F
_WGS84_EP2 = _WGS84_E2 / (1.0 - _WGS84_E2)
_UTM_K0 = 0.9996


def wgs84_to_utm(lon_deg: float, lat_deg: float, force_zone: int | None = None) -> Tuple[float, float, str]:
    """Project WGS84 (lon, lat) in degrees to UTM (easting_m, northing_m, zone_label)."""
    zone = force_zone if force_zone is not None else int(math.floor((lon_deg + 180.0) / 6.0)) + 1
    zone = max(1, min(60, zone))
    lon0 = math.radians((zone - 1) * 6 - 180 + 3)
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)

    sin_lat = math.sin(lat)
    cos_lat = math.cos(lat)
    tan_lat = math.tan(lat)

    n_val = _WGS84_A / math.sqrt(1.0 - _WGS84_E2 * sin_lat * sin_lat)
    t_val = tan_lat * tan_lat
    c_val = _WGS84_EP2 * cos_lat * cos_lat
    a_val = cos_lat * (lon - lon0)

    e2 = _WGS84_E2
    m_val = _WGS84_A * (
        (1.0 - e2 / 4.0 - 3.0 * e2**2 / 64.0 - 5.0 * e2**3 / 256.0) * lat
        - (3.0 * e2 / 8.0 + 3.0 * e2**2 / 32.0 + 45.0 * e2**3 / 1024.0) * math.sin(2.0 * lat)
        + (15.0 * e2**2 / 256.0 + 45.0 * e2**3 / 1024.0) * math.sin(4.0 * lat)
        - (35.0 * e2**3 / 3072.0) * math.sin(6.0 * lat)
    )

    easting = 500000.0 + _UTM_K0 * n_val * (
        a_val
        + (1.0 - t_val + c_val) * a_val**3 / 6.0
        + (5.0 - 18.0 * t_val + t_val**2 + 72.0 * c_val - 58.0 * _WGS84_EP2) * a_val**5 / 120.0
    )
    northing = _UTM_K0 * (
        m_val
        + n_val
        * tan_lat
        * (
            a_val**2 / 2.0
            + (5.0 - t_val + 9.0 * c_val + 4.0 * c_val**2) * a_val**4 / 24.0
            + (61.0 - 58.0 * t_val + t_val**2 + 600.0 * c_val - 330.0 * _WGS84_EP2) * a_val**6 / 720.0
        )
    )
    hemi = "N" if lat_deg >= 0.0 else "S"
    if lat_deg < 0.0:
        northing += 10000000.0
    return easting, northing, f"{zone}{hemi}"


def _parse_coord_block(text: str) -> List[Tuple[float, float, float]]:
    """Parse a whitespace-separated KML coordinates text block into (lon, lat, elev) tuples."""
    coords: List[Tuple[float, float, float]] = []
    if not text:
        return coords
    for token in text.strip().split():
        parts = token.split(",")
        if len(parts) < 2:
            continue
        lon = float(parts[0])
        lat = float(parts[1])
        elev = float(parts[2]) if len(parts) >= 3 and parts[2].strip() != "" else 0.0
        coords.append((lon, lat, elev))
    return coords


def _shoelace_area(xy_pts: List[Tuple[float, float]]) -> float:
    """Compute planar polygon area from a list of (x, y) coordinates."""
    if len(xy_pts) < 3:
        return 0.0
    total = 0.0
    n = len(xy_pts)
    for i in range(n):
        x1, y1 = xy_pts[i]
        x2, y2 = xy_pts[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return abs(total) * 0.5


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def extract_kml_records(
    kml_path: Path,
    include_utm: bool = True,
    utm_zone: int | None = None,
) -> List[Dict[str, object]]:
    """Extract structured vertex records from all Placemarks in a KML file."""
    tree = ET.parse(kml_path)
    root = tree.getroot()

    records: List[Dict[str, object]] = []
    feature_idx = 0

    for elem in root.iter():
        if _local_tag(elem.tag) != "Placemark":
            continue

        name = "Unnamed"
        for child in elem:
            if _local_tag(child.tag) == "name" and child.text:
                name = child.text.strip()
                break

        geometries: List[Tuple[str, List[Tuple[float, float, float]]]] = []
        for sub in elem.iter():
            tag = _local_tag(sub.tag)
            if tag in ("Point", "LineString"):
                for c_el in sub.iter():
                    if _local_tag(c_el.tag) == "coordinates" and c_el.text:
                        pts = _parse_coord_block(c_el.text)
                        if pts:
                            geometries.append((tag, pts))
            elif tag == "Polygon":
                for sub_p in sub.iter():
                    if _local_tag(sub_p.tag) == "outerBoundaryIs":
                        for c_el in sub_p.iter():
                            if _local_tag(c_el.tag) == "coordinates" and c_el.text:
                                pts = _parse_coord_block(c_el.text)
                                if pts:
                                    geometries.append(("Polygon", pts))

        for geom_type, pts in geometries:
            feature_idx += 1
            utm_pts = [wgs84_to_utm(lon, lat, utm_zone) for lon, lat, _ in pts] if include_utm else []
            area_m2 = _shoelace_area([(u[0], u[1]) for u in utm_pts]) if (include_utm and geom_type == "Polygon") else 0.0

            chainage = 0.0
            for v_idx, (lon, lat, elev) in enumerate(pts):
                row: Dict[str, object] = {
                    "feature_id": f"F{feature_idx:03d}",
                    "placemark_name": name,
                    "geometry_type": geom_type,
                    "vertex_index": v_idx,
                    "longitude_deg": round(lon, 8),
                    "latitude_deg": round(lat, 8),
                    "elevation_m": round(elev, 4),
                }
                if include_utm:
                    e_m, n_m, z_lbl = utm_pts[v_idx]
                    if v_idx > 0:
                        prev_e, prev_n, _ = utm_pts[v_idx - 1]
                        chainage += math.hypot(e_m - prev_e, n_m - prev_n)
                    row["utm_zone"] = z_lbl
                    row["easting_m"] = round(e_m, 4)
                    row["northing_m"] = round(n_m, 4)
                    row["chainage_m"] = round(chainage, 4)
                    row["polygon_area_m2"] = round(area_m2, 4) if geom_type == "Polygon" else ""
                records.append(row)

    return records


def write_csv(records: List[Dict[str, object]], output_path: Path) -> None:
    """Write extracted coordinate records to CSV."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not records:
        raise ValueError("No KML placemark coordinates were found in the input file.")
    fieldnames = list(records[0].keys())
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract KML placemarks, paths, and polygons into structured CSV coordinates and elevations."
    )
    parser.add_argument("-i", "--input", required=True, type=Path, help="Input KML file path.")
    parser.add_argument("-o", "--output", required=True, type=Path, help="Output CSV file path.")
    parser.add_argument("--no-utm", action="store_true", help="Export WGS84 lon/lat/elevation only (skip UTM projection).")
    parser.add_argument("--utm-zone", type=int, default=None, help="Optional fixed UTM zone number (1-60).")
    return parser


def main(argv: List[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.input.is_file():
        print(f"Error: input KML not found: {args.input}", file=sys.stderr)
        return 1

    records = extract_kml_records(args.input, include_utm=not args.no_utm, utm_zone=args.utm_zone)
    write_csv(records, args.output)

    features = len({r["feature_id"] for r in records})
    elevs = [float(r["elevation_m"]) for r in records]
    print(
        f"Extracted {len(records)} vertices across {features} feature(s) "
        f"(elevation {min(elevs):.2f} to {max(elevs):.2f} m) -> {args.output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
