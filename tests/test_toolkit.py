#!/usr/bin/env python3
"""Automated verification tests for eng-hydrology-cad-tools."""

from __future__ import annotations

import csv
import math
from pathlib import Path
import re
import tempfile
import unittest

from scripts import (
    cad_script_generator,
    kml_elevation_extractor,
    rational_drainage_sizer,
    swmm_inp_helper,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLES_DIR = REPO_ROOT / "samples"
SCRIPTS_DIR = REPO_ROOT / "scripts"


class TestKmlElevationExtractor(unittest.TestCase):
    def test_wgs84_to_utm_zone_and_accuracy(self) -> None:
        # Known reference: 73.05 E, 33.70 N lies in UTM Zone 43N
        easting, northing, zone = kml_elevation_extractor.wgs84_to_utm(73.05, 33.70)
        self.assertEqual(zone, "43N")
        self.assertGreater(easting, 310000.0)
        self.assertLess(easting, 330000.0)
        self.assertGreater(northing, 3720000.0)
        self.assertLess(northing, 3740000.0)

    def test_extract_sample_kml_and_cli(self) -> None:
        kml_file = SAMPLES_DIR / "sample_site.kml"
        records = kml_elevation_extractor.extract_kml_records(kml_file, include_utm=True)
        # 5 polygon vertices + 4 linestring vertices + 2 point placemarks = 11 rows
        self.assertEqual(len(records), 11)

        poly_rows = [r for r in records if r["geometry_type"] == "Polygon"]
        self.assertEqual(len(poly_rows), 5)
        area_m2 = float(poly_rows[0]["polygon_area_m2"])
        # ~148 m x 100 m site rectangle -> expect ~14,000-16,000 m^2
        self.assertGreater(area_m2, 13000.0)
        self.assertLess(area_m2, 17000.0)

        line_rows = [r for r in records if r["geometry_type"] == "LineString"]
        self.assertEqual(len(line_rows), 4)
        self.assertEqual(float(line_rows[0]["chainage_m"]), 0.0)
        self.assertGreater(float(line_rows[-1]["chainage_m"]), 120.0)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_csv = Path(tmpdir) / "extracted.csv"
            rc = kml_elevation_extractor.main(["-i", str(kml_file), "-o", str(out_csv)])
            self.assertEqual(rc, 0)
            self.assertTrue(out_csv.is_file())
            with out_csv.open(encoding="utf-8", newline="") as handle:
                written = list(csv.DictReader(handle))
            self.assertEqual(len(written), 11)


class TestRationalDrainageSizer(unittest.TestCase):
    def test_rational_formula_exact(self) -> None:
        # Q = C * I * A / 3600 = 0.80 * 75 * 1650 / 3600 = 27.500 L/s
        q = rational_drainage_sizer.rational_peak_flow_lps(1650.0, 0.80, 75.0)
        self.assertAlmostEqual(q, 27.5, places=6)

    def test_manning_circular_pipe_math(self) -> None:
        # Half-full circular pipe: A = pi*D^2/8, P = pi*D/2, R = D/4
        d = 0.200
        s = 0.01
        n = 0.012
        q_lps, vel, area, perim, hyd_r = rational_drainage_sizer.manning_circular_partial(d, 0.50, s, n)
        expected_area = math.pi * d * d / 8.0
        expected_r = d / 4.0
        expected_vel = (1.0 / n) * (expected_r ** (2.0 / 3.0)) * math.sqrt(s)
        self.assertAlmostEqual(area, expected_area, places=6)
        self.assertAlmostEqual(hyd_r, expected_r, places=6)
        self.assertAlmostEqual(vel, expected_vel, places=6)
        self.assertAlmostEqual(q_lps, 1000.0 * expected_area * expected_vel, places=4)

    def test_manning_rectangular_channel_and_froude(self) -> None:
        # Width 0.50 m, depth 0.25 m, slope 0.01, n=0.014
        q_lps, vel, fr, area, perim, hyd_r = rational_drainage_sizer.manning_rect_channel(0.50, 0.25, 0.01, 0.014)
        self.assertAlmostEqual(area, 0.125, places=6)
        self.assertAlmostEqual(perim, 1.000, places=6)
        self.assertAlmostEqual(hyd_r, 0.125, places=6)
        expected_vel = (1.0 / 0.014) * (0.125 ** (2.0 / 3.0)) * math.sqrt(0.01)
        expected_fr = expected_vel / math.sqrt(9.81 * 0.25)
        self.assertAlmostEqual(vel, expected_vel, places=6)
        self.assertAlmostEqual(fr, expected_fr, places=6)
        self.assertAlmostEqual(q_lps, 1000.0 * 0.125 * expected_vel, places=4)

    def test_batch_and_single_cli(self) -> None:
        in_csv = SAMPLES_DIR / "sample_catchments.csv"
        with tempfile.TemporaryDirectory() as tmpdir:
            out_csv = Path(tmpdir) / "sized.csv"
            rc = rational_drainage_sizer.main(["-i", str(in_csv), "-o", str(out_csv)])
            self.assertEqual(rc, 0)
            with out_csv.open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 5)
            for r in rows:
                self.assertLessEqual(float(r["pipe_utilization_pct"]), 100.0)
                self.assertGreaterEqual(float(r["channel_freeboard_m"]), 0.099)

        rc_single = rational_drainage_sizer.main(
            ["--catchment-id", "TEST-1", "--area", "1000", "--runoff-c", "0.85", "--intensity", "75", "--slope", "0.01"]
        )
        self.assertEqual(rc_single, 0)


class TestCadScriptGenerator(unittest.TestCase):
    def test_generate_3d_and_2d_scripts(self) -> None:
        in_csv = SAMPLES_DIR / "sample_coordinates.csv"
        features = cad_script_generator.load_features(in_csv)
        self.assertEqual(len(features), 7)

        scr_3d = cad_script_generator.generate_autocad_script(features, mode="3d")
        self.assertIn("3DPOLY", scr_3d)
        self.assertIn("OSMODE 0", scr_3d)
        self.assertIn("ZOOM E", scr_3d)
        self.assertIn("STORM_JUNCTIONS", scr_3d)
        self.assertIn("DETENTION_BASIN", scr_3d)

        scr_2d = cad_script_generator.generate_autocad_script(features, mode="2d")
        self.assertIn("PLINE", scr_2d)
        self.assertNotIn("3DPOLY", scr_2d)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_scr = Path(tmpdir) / "network.scr"
            rc = cad_script_generator.main(["-i", str(in_csv), "-o", str(out_scr), "--mode", "3d"])
            self.assertEqual(rc, 0)
            self.assertTrue(out_scr.is_file())


class TestSwmmInpHelper(unittest.TestCase):
    def test_export_and_validate_clean_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_inp = Path(tmpdir) / "sample_model.inp"
            rc_exp = swmm_inp_helper.main(
                [
                    "export",
                    "--junctions",
                    str(SAMPLES_DIR / "sample_junctions.csv"),
                    "--conduits",
                    str(SAMPLES_DIR / "sample_conduits.csv"),
                    "--subcatchments",
                    str(SAMPLES_DIR / "sample_catchments.csv"),
                    "-o",
                    str(out_inp),
                ]
            )
            self.assertEqual(rc_exp, 0)
            self.assertTrue(out_inp.is_file())

            report = swmm_inp_helper.validate_swmm_inp(out_inp)
            self.assertTrue(report["passed"], msg=f"Unexpected errors: {report['errors']}")
            self.assertEqual(report["counts"]["nodes"], 4)
            self.assertEqual(report["counts"]["conduits"], 3)
            self.assertEqual(report["counts"]["subcatchments"], 5)
            self.assertEqual(len(report["warnings"]), 0)

            rc_val = swmm_inp_helper.main(["validate", "-i", str(out_inp)])
            self.assertEqual(rc_val, 0)

    def test_validate_catches_crown_above_rim_and_unknown_node(self) -> None:
        bad_inp_text = (
            "[OPTIONS]\nLINK_OFFSETS DEPTH\n\n"
            "[JUNCTIONS]\n"
            "J1 100.0 0.25 0 0 0\n"
            "J2 99.5  1.00 0 0 0\n\n"
            "[CONDUITS]\n"
            "L1 J1 J2 25.0 0.012 0.0 0.0 0 0\n"
            "L2 J2 MISSING_OUT 25.0 0.012 0.0 0.0 0 0\n\n"
            "[XSECTIONS]\n"
            "L1 CIRCULAR 0.400 0 0 0 1\n"
            "L2 CIRCULAR 0.200 0 0 0 1\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_inp = Path(tmpdir) / "bad.inp"
            bad_inp.write_text(bad_inp_text, encoding="ascii")
            report = swmm_inp_helper.validate_swmm_inp(bad_inp)
            self.assertFalse(report["passed"])
            combined = "\n".join(report["errors"])
            self.assertIn("exceeds rim", combined)
            self.assertIn("MISSING_OUT", combined)
            rc = swmm_inp_helper.main(["validate", "-i", str(bad_inp)])
            self.assertEqual(rc, 1)


class TestRepositoryHygiene(unittest.TestCase):
    def test_no_hardcoded_windows_drive_paths_in_scripts(self) -> None:
        drive_pattern = re.compile(r"[A-Za-z]:[/\\]")
        for py_file in sorted(SCRIPTS_DIR.glob("*.py")):
            text = py_file.read_text(encoding="utf-8")
            self.assertIsNone(
                drive_pattern.search(text),
                msg=f"Hardcoded drive path detected in {py_file.name}",
            )


if __name__ == "__main__":
    unittest.main()
