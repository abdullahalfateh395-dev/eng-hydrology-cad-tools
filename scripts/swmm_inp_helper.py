#!/usr/bin/env python3
"""Validate and format subcatchment, junction, and conduit tables for EPA SWMM 5.2 .inp workflows.

Provides two subcommands:
  - export:   Converts junction, conduit, and subcatchment CSV tables into clean
              EPA SWMM 5.2 [JUNCTIONS], [OUTFALLS], [CONDUITS], [XSECTIONS],
              [SUBCATCHMENTS], and [COORDINATES] .inp sections.
  - validate: Audits an EPA SWMM .inp file for common hydraulic modeling errors
              (duplicate IDs, missing node references, adverse/flat slopes,
              crown-above-rim breaches that cause SWMM WARNING 02, and missing coordinates).
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
import sys
from typing import Dict, List, Tuple


def parse_swmm_inp(inp_path: Path) -> Dict[str, List[List[str]]]:
    """Parse an EPA SWMM .inp file into a dictionary of section_name -> tokenized rows."""
    sections: Dict[str, List[List[str]]] = defaultdict(list)
    current = ""
    for raw_line in inp_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.split(";", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip().upper()
        elif current:
            sections[current].append(line.split())
    return sections


def validate_swmm_inp(inp_path: Path) -> Dict[str, object]:
    """Audit an EPA SWMM .inp file and return a structured validation report."""
    sec = parse_swmm_inp(inp_path)
    errors: List[str] = []
    warnings: List[str] = []

    # 1. Collect all valid node IDs and rims
    node_elev: Dict[str, float] = {}
    node_rim: Dict[str, float] = {}
    seen_nodes: set[str] = set()

    for sec_name in ("JUNCTIONS", "STORAGE", "OUTFALLS"):
        for row in sec.get(sec_name, []):
            nid = row[0]
            if nid in seen_nodes:
                errors.append(f"Duplicate node ID '{nid}' in [{sec_name}].")
            seen_nodes.add(nid)
            inv = float(row[1])
            node_elev[nid] = inv
            if sec_name in ("JUNCTIONS", "STORAGE") and len(row) >= 3:
                node_rim[nid] = inv + float(row[2])

    # 2. Check conduits, slopes, references, and crown-vs-rim clearance
    xsec_height: Dict[str, float] = {}
    for row in sec.get("XSECTIONS", []):
        if len(row) >= 3:
            try:
                xsec_height[row[0]] = float(row[2])
            except ValueError:
                pass

    link_offsets = "DEPTH"
    for row in sec.get("OPTIONS", []):
        if len(row) >= 2 and row[0].upper() == "LINK_OFFSETS":
            link_offsets = row[1].upper()

    seen_links: set[str] = set()
    for row in sec.get("CONDUITS", []):
        if len(row) < 7:
            errors.append(f"Malformed [CONDUITS] row: {' '.join(row)}")
            continue
        cid, u_node, v_node = row[0], row[1], row[2]
        length = float(row[3])
        in_off, out_off = float(row[5]), float(row[6])

        if cid in seen_links:
            errors.append(f"Duplicate conduit ID '{cid}'.")
        seen_links.add(cid)

        if u_node not in seen_nodes:
            errors.append(f"Conduit '{cid}' references unknown upstream node '{u_node}'.")
        if v_node not in seen_nodes:
            errors.append(f"Conduit '{cid}' references unknown downstream node '{v_node}'.")
        if length <= 0:
            errors.append(f"Conduit '{cid}' has non-positive length ({length}).")

        if u_node in node_elev and v_node in node_elev:
            z0 = in_off if link_offsets == "ELEVATION" else (node_elev[u_node] + in_off)
            z1 = out_off if link_offsets == "ELEVATION" else (node_elev[v_node] + out_off)
            if z1 >= z0:
                warnings.append(f"Conduit '{cid}' ({u_node}->{v_node}) has flat or adverse slope ({z0:.3f} -> {z1:.3f} m).")
            h_geom = xsec_height.get(cid, 0.0)
            if h_geom > 0:
                if u_node in node_rim and z0 + h_geom > node_rim[u_node] + 1e-4:
                    errors.append(
                        f"Conduit '{cid}' upstream crown ({z0 + h_geom:.3f} m) exceeds rim at '{u_node}' ({node_rim[u_node]:.3f} m)."
                    )
                if v_node in node_rim and z1 + h_geom > node_rim[v_node] + 1e-4:
                    errors.append(
                        f"Conduit '{cid}' downstream crown ({z1 + h_geom:.3f} m) exceeds rim at '{v_node}' ({node_rim[v_node]:.3f} m)."
                    )

        if cid not in xsec_height:
            errors.append(f"Conduit '{cid}' is missing a matching entry in [XSECTIONS].")

    # 3. Check subcatchments
    seen_subs: set[str] = set()
    for row in sec.get("SUBCATCHMENTS", []):
        if len(row) < 6:
            errors.append(f"Malformed [SUBCATCHMENTS] row: {' '.join(row)}")
            continue
        sid, outlet = row[0], row[2]
        area_ha = float(row[3])
        if sid in seen_subs:
            errors.append(f"Duplicate subcatchment ID '{sid}'.")
        seen_subs.add(sid)
        if outlet not in seen_nodes:
            errors.append(f"Subcatchment '{sid}' drains to unknown outlet node '{outlet}'.")
        if area_ha <= 0:
            errors.append(f"Subcatchment '{sid}' has non-positive area ({area_ha}).")

    # 4. Check coordinates coverage
    coord_nodes = {row[0] for row in sec.get("COORDINATES", []) if row}
    missing_coords = sorted(seen_nodes - coord_nodes)
    if missing_coords:
        warnings.append(f"{len(missing_coords)} node(s) missing [COORDINATES]: {', '.join(missing_coords[:5])}")

    return {
        "file": str(inp_path),
        "link_offsets": link_offsets,
        "counts": {
            "nodes": len(seen_nodes),
            "conduits": len(seen_links),
            "subcatchments": len(seen_subs),
            "coordinates": len(coord_nodes),
        },
        "errors": errors,
        "warnings": warnings,
        "passed": len(errors) == 0,
    }


def export_swmm_inp(
    junctions_csv: Path,
    output_inp: Path,
    conduits_csv: Path | None = None,
    subcatchments_csv: Path | None = None,
    title: str = "Generated EPA SWMM 5.2 Model",
) -> Tuple[int, int, int]:
    """Format junction, conduit, and subcatchment CSV tables into a valid SWMM 5.2 .inp file."""
    junc_rows: List[str] = []
    outfall_rows: List[str] = []
    coord_rows: List[str] = []

    with junctions_csv.open(encoding="utf-8-sig", newline="") as handle:
        for r in csv.DictReader(handle):
            nid = r["node_id"].strip()
            ntype = r.get("node_type", "JUNCTION").strip().upper()
            inv = float(r["invert_m"])
            max_d = float(r.get("max_depth_m", 1.5) or 1.5)
            x = float(r["x"])
            y = float(r["y"])
            if ntype == "OUTFALL":
                outfall_rows.append(f"{nid:<14s} {inv:>10.3f}  FREE        NO")
            else:
                junc_rows.append(f"{nid:<14s} {inv:>10.3f} {max_d:>8.3f}  0.000   0.000   0.000")
            coord_rows.append(f"{nid:<14s} {x:>12.3f} {y:>12.3f}")

    conduit_rows: List[str] = []
    xsec_rows: List[str] = []
    if conduits_csv and conduits_csv.is_file():
        with conduits_csv.open(encoding="utf-8-sig", newline="") as handle:
            for r in csv.DictReader(handle):
                cid = r["link_id"].strip()
                u = r["from_node"].strip()
                v = r["to_node"].strip()
                length = float(r["length_m"])
                manning_n = float(r.get("manning_n", 0.012) or 0.012)
                in_off = float(r.get("in_offset_m", 0.0) or 0.0)
                out_off = float(r.get("out_offset_m", 0.0) or 0.0)
                shape = r.get("shape", "CIRCULAR").strip().upper()
                g1 = float(r.get("geom1_m", 0.200) or 0.200)
                g2 = float(r.get("geom2_m", 0.0) or 0.0)
                barrels = int(r.get("barrels", 1) or 1)
                conduit_rows.append(
                    f"{cid:<14s} {u:<12s} {v:<12s} {length:>8.2f} {manning_n:>7.4f} {in_off:>8.3f} {out_off:>8.3f}  0  0"
                )
                xsec_rows.append(f"{cid:<14s} {shape:<12s} {g1:>8.3f} {g2:>8.3f}  0.000  0.000  {barrels}")

    sub_rows: List[str] = []
    subarea_rows: List[str] = []
    if subcatchments_csv and subcatchments_csv.is_file():
        with subcatchments_csv.open(encoding="utf-8-sig", newline="") as handle:
            for r in csv.DictReader(handle):
                sid = r["catchment_id"].strip()
                outlet = r.get("outlet_node", "J-01").strip()
                area_ha = float(r["area_m2"]) / 10000.0
                pct_imp = float(r.get("pct_imperv", float(r.get("runoff_c", 0.75)) * 100.0))
                width_m = float(r.get("width_m", max(5.0, (float(r["area_m2"]) ** 0.5))))
                slope_pct = float(r.get("slope", 0.01)) * 100.0
                sub_rows.append(
                    f"{sid:<14s} RG-01        {outlet:<12s} {area_ha:>8.4f} {pct_imp:>6.1f} {width_m:>8.2f} {slope_pct:>6.2f}  0"
                )
                subarea_rows.append(f"{sid:<14s} 0.012   0.150   0.800   2.500   25      OUTLET")

    blocks = [
        f"[TITLE]\n;;{title}\n",
        (
            "[OPTIONS]\n"
            "FLOW_UNITS           LPS\n"
            "INFILTRATION         HORTON\n"
            "FLOW_ROUTING         DYNWAVE\n"
            "LINK_OFFSETS         DEPTH\n"
            "ALLOW_PONDING        NO\n"
            "ROUTING_STEP         00:00:05\n"
        ),
        "[JUNCTIONS]\n;;Name         Elevation   MaxDepth  InitD   SurD    Aponded\n" + "\n".join(junc_rows) + "\n",
    ]
    if outfall_rows:
        blocks.append("[OUTFALLS]\n;;Name         Elevation   Type        Gated\n" + "\n".join(outfall_rows) + "\n")
    if conduit_rows:
        blocks.append(
            "[CONDUITS]\n;;Name         From         To           Length   Rough   InOff    OutOff   Q0 Qmax\n"
            + "\n".join(conduit_rows)
            + "\n"
        )
        blocks.append(
            "[XSECTIONS]\n;;Link         Shape        Geom1    Geom2    Geom3  Geom4  Barrels\n"
            + "\n".join(xsec_rows)
            + "\n"
        )
    if sub_rows:
        blocks.append(
            "[SUBCATCHMENTS]\n;;Name         RainGage     Outlet       Area_ha  %Imp   Width    %Slope CurbLen\n"
            + "\n".join(sub_rows)
            + "\n"
        )
        blocks.append(
            "[SUBAREAS]\n;;Subcatchment N-Imp   N-Perv  S-Imp   S-Perv  PctZero RouteTo\n"
            + "\n".join(subarea_rows)
            + "\n"
        )
    blocks.append("[COORDINATES]\n;;Node         X-Coord      Y-Coord\n" + "\n".join(coord_rows) + "\n")

    output_inp.parent.mkdir(parents=True, exist_ok=True)
    output_inp.write_text("\n".join(blocks), encoding="ascii")
    return len(junc_rows) + len(outfall_rows), len(conduit_rows), len(sub_rows)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate and format EPA SWMM 5.2 .inp drainage models and tabular CSV inputs."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_exp = sub.add_parser("export", help="Build EPA SWMM .inp sections from CSV tables.")
    p_exp.add_argument("--junctions", required=True, type=Path, help="Junctions/outfalls CSV file.")
    p_exp.add_argument("--conduits", type=Path, default=None, help="Optional conduits CSV file.")
    p_exp.add_argument("--subcatchments", type=Path, default=None, help="Optional subcatchments CSV file.")
    p_exp.add_argument("-o", "--output", required=True, type=Path, help="Output SWMM .inp file path.")
    p_exp.add_argument("--title", default="Generated EPA SWMM 5.2 Model", help="Model title header.")

    p_val = sub.add_parser("validate", help="Audit an EPA SWMM .inp file for topology, slope, and crown-rim errors.")
    p_val.add_argument("-i", "--input", required=True, type=Path, help="Input EPA SWMM .inp file path.")
    p_val.add_argument("--json", action="store_true", help="Print machine-readable JSON validation summary.")
    return parser


def main(argv: List[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "export":
        if not args.junctions.is_file():
            print(f"Error: junctions CSV not found: {args.junctions}", file=sys.stderr)
            return 1
        n_nodes, n_links, n_subs = export_swmm_inp(
            junctions_csv=args.junctions,
            output_inp=args.output,
            conduits_csv=args.conduits,
            subcatchments_csv=args.subcatchments,
            title=args.title,
        )
        print(f"Exported SWMM .inp ({n_nodes} nodes, {n_links} conduits, {n_subs} subcatchments) -> {args.output}")
        return 0

    if not args.input.is_file():
        print(f"Error: SWMM .inp not found: {args.input}", file=sys.stderr)
        return 1
    report = validate_swmm_inp(args.input)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        c = report["counts"]
        print(
            f"SWMM Validation ({'PASS' if report['passed'] else 'FAIL'}): "
            f"{c['nodes']} nodes, {c['conduits']} conduits, {c['subcatchments']} subcatchments | "
            f"Errors: {len(report['errors'])}, Warnings: {len(report['warnings'])}"
        )
        for err in report["errors"]:
            print(f"  [ERROR] {err}")
        for warn in report["warnings"]:
            print(f"  [WARN]  {warn}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
