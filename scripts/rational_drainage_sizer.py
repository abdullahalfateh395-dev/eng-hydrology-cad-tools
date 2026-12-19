#!/usr/bin/env python3
"""Rational Method runoff calculator and Manning pipe/RCC channel sizer.

Calculates peak stormwater runoff using the Rational Method:
    Q (L/s) = C * I (mm/h) * A (m^2) / 3600

Then sizes both:
  1. Circular gravity storm pipes using partial-flow Manning's equation
     (default design fill ratio y/D = 0.75 and 85% conservative derating).
  2. Rectangular precast/RCC open or grated channels using Manning's equation
     with minimum freeboard, normal depth, velocity, and Froude number checks.
"""

from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path
import sys
from typing import Dict, List, Tuple

GRAVITY_M_S2 = 9.81

# Standard nominal circular storm pipe catalog: (DN_mm, internal_diameter_m)
DEFAULT_PIPE_CATALOG: List[Tuple[int, float]] = [
    (100, 0.094),
    (150, 0.141),
    (200, 0.188),
    (250, 0.235),
    (300, 0.282),
    (375, 0.355),
    (450, 0.426),
    (525, 0.500),
    (600, 0.570),
]

# Standard rectangular RCC open/grated drain sections: (width_m, total_depth_m)
DEFAULT_CHANNEL_CATALOG: List[Tuple[float, float]] = [
    (0.30, 0.30),
    (0.35, 0.35),
    (0.45, 0.35),
    (0.50, 0.40),
    (0.60, 0.45),
    (0.75, 0.50),
    (0.90, 0.60),
    (1.20, 0.80),
]


def rational_peak_flow_lps(area_m2: float, runoff_c: float, intensity_mm_h: float) -> float:
    """Compute peak runoff Q (L/s) via Q = C * I * A / 3600."""
    if area_m2 < 0 or not (0.0 <= runoff_c <= 1.0) or intensity_mm_h < 0:
        raise ValueError("Area and intensity must be non-negative and runoff_c must lie in [0, 1].")
    return (runoff_c * intensity_mm_h * area_m2) / 3600.0


def manning_circular_partial(
    diameter_m: float,
    fill_ratio: float,
    slope: float,
    manning_n: float = 0.012,
) -> Tuple[float, float, float, float, float]:
    """Return (Q_lps, velocity_m_s, area_m2, wetted_perimeter_m, hydraulic_radius_m)."""
    if diameter_m <= 0 or slope <= 0 or manning_n <= 0:
        raise ValueError("Pipe diameter, slope, and Manning n must be positive.")
    f = max(1e-6, min(0.999999, fill_ratio))
    theta = 2.0 * math.acos(max(-1.0, min(1.0, 1.0 - 2.0 * f)))
    area = (diameter_m * diameter_m / 8.0) * (theta - math.sin(theta))
    perim = 0.5 * diameter_m * theta
    hyd_r = area / perim
    vel = (1.0 / manning_n) * (hyd_r ** (2.0 / 3.0)) * math.sqrt(slope)
    return 1000.0 * area * vel, vel, area, perim, hyd_r


def size_circular_pipe(
    q_design_lps: float,
    slope: float,
    manning_n: float = 0.012,
    max_fill_ratio: float = 0.75,
    derate: float = 0.85,
    min_dn_mm: int = 150,
    catalog: List[Tuple[int, float]] = DEFAULT_PIPE_CATALOG,
) -> Dict[str, object]:
    """Select the smallest circular pipe meeting design flow at target partial fill."""
    selected = catalog[-1]
    cap_derated = 0.0
    for dn_mm, id_m in catalog:
        if dn_mm < min_dn_mm:
            continue
        q_lim, _, _, _, _ = manning_circular_partial(id_m, max_fill_ratio, slope, manning_n)
        if q_design_lps <= derate * q_lim:
            selected = (dn_mm, id_m)
            cap_derated = derate * q_lim
            break
    else:
        dn_mm, id_m = selected
        q_lim, _, _, _, _ = manning_circular_partial(id_m, max_fill_ratio, slope, manning_n)
        cap_derated = derate * q_lim

    dn_mm, id_m = selected
    # Solve normal fill ratio via bisection
    lo, hi = 1e-4, 0.99
    for _ in range(45):
        mid = 0.5 * (lo + hi)
        q_mid, _, _, _, _ = manning_circular_partial(id_m, mid, slope, manning_n)
        if q_mid < q_design_lps:
            lo = mid
        else:
            hi = mid
    _, vel, area, perim, hyd_r = manning_circular_partial(id_m, hi, slope, manning_n)
    util_pct = (100.0 * q_design_lps / cap_derated) if cap_derated > 0 else 0.0
    vel_flag = "OK" if (0.60 <= vel <= 3.00) else ("LOW_SELF_CLEANSE" if vel < 0.60 else "HIGH_SCOUR_RISK")

    return {
        "pipe_dn_mm": dn_mm,
        "pipe_id_m": round(id_m, 4),
        "pipe_capacity_derated_lps": round(cap_derated, 3),
        "pipe_utilization_pct": round(util_pct, 2),
        "pipe_fill_pct": round(100.0 * hi, 2),
        "pipe_velocity_m_s": round(vel, 3),
        "pipe_velocity_check": vel_flag,
    }


def manning_rect_channel(
    width_m: float,
    depth_m: float,
    slope: float,
    manning_n: float = 0.014,
) -> Tuple[float, float, float, float, float, float]:
    """Return (Q_lps, velocity_m_s, froude, area_m2, wetted_perimeter_m, hydraulic_radius_m)."""
    if width_m <= 0 or depth_m <= 0 or slope <= 0 or manning_n <= 0:
        raise ValueError("Channel width, depth, slope, and Manning n must be positive.")
    area = width_m * depth_m
    perim = width_m + 2.0 * depth_m
    hyd_r = area / perim
    vel = (1.0 / manning_n) * (hyd_r ** (2.0 / 3.0)) * math.sqrt(slope)
    froude = vel / math.sqrt(GRAVITY_M_S2 * depth_m)
    return 1000.0 * area * vel, vel, froude, area, perim, hyd_r


def size_rectangular_channel(
    q_design_lps: float,
    slope: float,
    manning_n: float = 0.014,
    min_freeboard_m: float = 0.10,
    catalog: List[Tuple[float, float]] = DEFAULT_CHANNEL_CATALOG,
) -> Dict[str, object]:
    """Select the smallest rectangular RCC open/grated channel preserving freeboard."""
    selected = catalog[-1]
    cap_lps = 0.0
    for width_m, total_depth_m in catalog:
        y_allow = max(0.05, total_depth_m - min_freeboard_m)
        q_cap, _, _, _, _, _ = manning_rect_channel(width_m, y_allow, slope, manning_n)
        if q_design_lps <= q_cap:
            selected = (width_m, total_depth_m)
            cap_lps = q_cap
            break
    else:
        width_m, total_depth_m = selected
        y_allow = max(0.05, total_depth_m - min_freeboard_m)
        cap_lps, _, _, _, _, _ = manning_rect_channel(width_m, y_allow, slope, manning_n)

    width_m, total_depth_m = selected
    lo, hi = 1e-4, total_depth_m * 1.5
    for _ in range(45):
        mid = 0.5 * (lo + hi)
        q_mid, _, _, _, _, _ = manning_rect_channel(width_m, mid, slope, manning_n)
        if q_mid < q_design_lps:
            lo = mid
        else:
            hi = mid
    _, vel, froude, _, _, _ = manning_rect_channel(width_m, hi, slope, manning_n)
    freeboard = total_depth_m - hi
    regime = "Subcritical" if froude < 0.95 else ("Near-Critical" if froude <= 1.05 else "Supercritical")

    return {
        "channel_section_m": f"{width_m:.2f}x{total_depth_m:.2f}",
        "channel_capacity_lps": round(cap_lps, 3),
        "channel_normal_depth_m": round(hi, 4),
        "channel_freeboard_m": round(freeboard, 4),
        "channel_velocity_m_s": round(vel, 3),
        "channel_froude": round(froude, 3),
        "channel_regime": regime,
    }


def evaluate_catchment(
    catchment_id: str,
    area_m2: float,
    runoff_c: float,
    intensity_mm_h: float,
    slope: float,
    duration_min: float = 60.0,
    pipe_n: float = 0.012,
    channel_n: float = 0.014,
    fill_ratio: float = 0.75,
    derate: float = 0.85,
    freeboard_m: float = 0.10,
) -> Dict[str, object]:
    """Run full Rational runoff + circular pipe + rectangular RCC channel sizing for one catchment."""
    q_lps = rational_peak_flow_lps(area_m2, runoff_c, intensity_mm_h)
    depth_mm = intensity_mm_h * (duration_min / 60.0)
    vol_m3 = runoff_c * area_m2 * (depth_mm / 1000.0)

    pipe_res = size_circular_pipe(q_lps, slope, pipe_n, fill_ratio, derate)
    chan_res = size_rectangular_channel(q_lps, slope, channel_n, freeboard_m)

    result: Dict[str, object] = {
        "catchment_id": catchment_id,
        "area_m2": round(area_m2, 3),
        "runoff_c": round(runoff_c, 4),
        "intensity_mm_h": round(intensity_mm_h, 3),
        "duration_min": round(duration_min, 2),
        "slope_m_m": round(slope, 5),
        "peak_q_lps": round(q_lps, 3),
        "event_volume_m3": round(vol_m3, 3),
    }
    result.update(pipe_res)
    result.update(chan_res)
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compute Rational Method peak runoff (Q = C*I*A/3600) and size circular pipes and rectangular RCC channels."
    )
    parser.add_argument("-i", "--input", type=Path, help="Input catchment CSV (columns: catchment_id,area_m2,runoff_c,intensity_mm_h,slope[,duration_min]).")
    parser.add_argument("-o", "--output", type=Path, help="Output sized drainage CSV path (batch mode).")
    parser.add_argument("--catchment-id", default="C-01", help="Catchment ID for single-calculation CLI mode.")
    parser.add_argument("--area", type=float, help="Catchment area in m^2 (single-calculation mode).")
    parser.add_argument("--runoff-c", type=float, help="Dimensionless runoff coefficient C in [0, 1].")
    parser.add_argument("--intensity", type=float, help="Design rainfall intensity I in mm/h.")
    parser.add_argument("--slope", type=float, default=0.01, help="Longitudinal bed slope in m/m (default: 0.01).")
    parser.add_argument("--duration", type=float, default=60.0, help="Storm duration in minutes (default: 60).")
    parser.add_argument("--pipe-n", type=float, default=0.012, help="Circular pipe Manning roughness n (default: 0.012).")
    parser.add_argument("--channel-n", type=float, default=0.014, help="Rectangular RCC channel Manning roughness n (default: 0.014).")
    parser.add_argument("--fill-ratio", type=float, default=0.75, help="Circular pipe max design fill y/D (default: 0.75).")
    parser.add_argument("--derate", type=float, default=0.85, help="Circular pipe capacity derating factor (default: 0.85).")
    parser.add_argument("--freeboard", type=float, default=0.10, help="Minimum rectangular channel freeboard in m (default: 0.10).")
    return parser


def main(argv: List[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.input:
        if not args.input.is_file():
            print(f"Error: input CSV not found: {args.input}", file=sys.stderr)
            return 1
        rows: List[Dict[str, object]] = []
        with args.input.open(encoding="utf-8-sig", newline="") as handle:
            for rec in csv.DictReader(handle):
                rows.append(
                    evaluate_catchment(
                        catchment_id=rec["catchment_id"].strip(),
                        area_m2=float(rec["area_m2"]),
                        runoff_c=float(rec["runoff_c"]),
                        intensity_mm_h=float(rec["intensity_mm_h"]),
                        slope=float(rec.get("slope", args.slope)),
                        duration_min=float(rec.get("duration_min", args.duration)),
                        pipe_n=args.pipe_n,
                        channel_n=args.channel_n,
                        fill_ratio=args.fill_ratio,
                        derate=args.derate,
                        freeboard_m=args.freeboard,
                    )
                )
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
                writer.writeheader()
                writer.writerows(rows)
            print(f"Sized {len(rows)} catchment(s) -> {args.output}")
        for r in rows:
            print(
                f"{r['catchment_id']:<8s} | Q={r['peak_q_lps']:>7.2f} L/s | "
                f"Pipe: DN{r['pipe_dn_mm']} (fill {r['pipe_fill_pct']:.1f}%, V={r['pipe_velocity_m_s']:.2f} m/s) | "
                f"RCC Channel: {r['channel_section_m']}m (y={r['channel_normal_depth_m']:.3f}m, Fr={r['channel_froude']:.2f})"
            )
        return 0

    if args.area is None or args.runoff_c is None or args.intensity is None:
        print("Error: provide either --input <csv> or all of --area, --runoff-c, and --intensity.", file=sys.stderr)
        return 1

    res = evaluate_catchment(
        catchment_id=args.catchment_id,
        area_m2=args.area,
        runoff_c=args.runoff_c,
        intensity_mm_h=args.intensity,
        slope=args.slope,
        duration_min=args.duration,
        pipe_n=args.pipe_n,
        channel_n=args.channel_n,
        fill_ratio=args.fill_ratio,
        derate=args.derate,
        freeboard_m=args.freeboard,
    )
    for k, v in res.items():
        print(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
