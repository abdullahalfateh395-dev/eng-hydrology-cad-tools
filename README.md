# eng-hydrology-cad-tools

Lightweight, zero-dependency Python CLI utilities that bridge geospatial KML data, Rational/Manning stormwater drainage sizing, EPA SWMM `.inp` workflows, and AutoCAD `.scr` drafting.

## Why This Toolkit Exists

Stormwater and site-drainage projects routinely bounce across disconnected formats: site boundaries and elevation paths start in Google Earth (`.kml`), runoff and conduit sizing happen in spreadsheets, hydraulic routing runs in EPA SWMM (`.inp`), and plan/profile linework is drafted in AutoCAD (`.scr`). Re-typing coordinates, catching SWMM crown-above-rim errors (`WARNING 02`) manually, or formatting AutoCAD layers by hand introduces transcription mistakes and slows iteration.

`eng-hydrology-cad-tools` provides four modular, pure Python standard-library CLI scripts to automate that handoff cleanly:

1. **Geospatial Extraction (`scripts/kml_elevation_extractor.py`)** — Parses KML `Point`, `LineString`, and `Polygon` placemarks into structured CSV tables with optional WGS84-to-UTM projection, cumulative path chainage, and planar polygon area.
2. **Hydraulic Sizing (`scripts/rational_drainage_sizer.py`)** — Computes Rational Method peak runoff ($Q = C \cdot I \cdot A / 3600$) and sizes both circular gravity storm pipes (partial-flow Manning equation with fill-ratio and derating controls) and rectangular RCC open/grated channels (normal depth, freeboard, velocity, and Froude number).
3. **CAD Drafting Automation (`scripts/cad_script_generator.py`)** — Converts CSV point, polyline, and polygon tables into deterministic 2D (`PLINE`) or 3D (`3DPOLY`) AutoCAD `.scr` scripts with automatic layer creation, ACI colors, structure markers, and text labels.
4. **EPA SWMM Workflow Helper (`scripts/swmm_inp_helper.py`)** — Exports tabular junction, conduit, and subcatchment CSVs into EPA SWMM 5.2 `.inp` sections and audits existing `.inp` models for duplicate IDs, unknown node references, adverse slopes, missing `[XSECTIONS]`/`[COORDINATES]`, and crown-above-rim clearances.

---

## Repository Structure

```text
eng-hydrology-cad-tools/
├── LICENSE
├── README.md
├── requirements.txt
├── samples/
│   ├── sample_catchments.csv
│   ├── sample_conduits.csv
│   ├── sample_coordinates.csv
│   ├── sample_junctions.csv
│   └── sample_site.kml
├── scripts/
│   ├── __init__.py
│   ├── cad_script_generator.py
│   ├── kml_elevation_extractor.py
│   ├── rational_drainage_sizer.py
│   └── swmm_inp_helper.py
└── tests/
    └── test_toolkit.py
```

---

## Setup & Installation

- **Requirements:** Python 3.9+ (uses only the Python standard library; no third-party packages are required).

```bash
git clone https://github.com/abdullahalfateh395-dev/eng-hydrology-cad-tools.git
cd eng-hydrology-cad-tools
```

(Optional) Create a virtual environment and check `requirements.txt`:

```bash
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

---

## CLI Usage Examples

Run all commands from the repository root. Every script supports `-h` / `--help` for full options.

### 1. Extract KML Coordinates, Elevations & UTM Projections

```bash
python scripts/kml_elevation_extractor.py -i samples/sample_site.kml -o out/site_coords.csv
```

Sample output:

```text
Extracted 11 vertices across 4 feature(s) (elevation 510.80 to 514.20 m) -> out/site_coords.csv
```

First rows of `out/site_coords.csv`:

```csv
feature_id,placemark_name,geometry_type,vertex_index,longitude_deg,latitude_deg,elevation_m,utm_zone,easting_m,northing_m,chainage_m,polygon_area_m2
F001,Site_Boundary,Polygon,0,73.05,33.7,514.2,43N,319277.6328,3730600.1186,0.0,14807.4023
F001,Site_Boundary,Polygon,1,73.0516,33.7,513.5,43N,319425.9399,3730597.3181,148.3336,14807.4023
```

### 2. Size Circular Storm Pipes & Rectangular RCC Channels

**Batch CSV mode:**

```bash
python scripts/rational_drainage_sizer.py -i samples/sample_catchments.csv -o out/sized_drainage.csv
```

Sample output:

```text
Sized 5 catchment(s) -> out/sized_drainage.csv
SUB-01   | Q=  15.94 L/s | Pipe: DN200 (fill 45.9%, V=1.28 m/s) | RCC Channel: 0.30x0.30m (y=0.053m, Fr=1.40)
SUB-02   | Q=  27.50 L/s | Pipe: DN250 (fill 47.6%, V=1.35 m/s) | RCC Channel: 0.30x0.30m (y=0.083m, Fr=1.23)
SUB-03   | Q=  32.50 L/s | Pipe: DN250 (fill 55.5%, V=1.31 m/s) | RCC Channel: 0.30x0.30m (y=0.099m, Fr=1.11)
SUB-04   | Q=  36.67 L/s | Pipe: DN250 (fill 64.6%, V=1.24 m/s) | RCC Channel: 0.30x0.30m (y=0.117m, Fr=0.97)
SUB-05   | Q=  75.00 L/s | Pipe: DN375 (fill 47.5%, V=1.62 m/s) | RCC Channel: 0.30x0.30m (y=0.184m, Fr=1.01)
```

**Single-catchment quick calculation:**

```bash
python scripts/rational_drainage_sizer.py --catchment-id ROOF-A --area 1200 --runoff-c 0.90 --intensity 75 --slope 0.015
```

Sample output:

```text
catchment_id: ROOF-A
area_m2: 1200.0
runoff_c: 0.9
intensity_mm_h: 75.0
duration_min: 60.0
slope_m_m: 0.015
peak_q_lps: 22.5
event_volume_m3: 81.0
pipe_dn_mm: 200
pipe_id_m: 0.188
pipe_capacity_derated_lps: 28.599
pipe_utilization_pct: 78.67
pipe_fill_pct: 56.4
pipe_velocity_m_s: 1.395
pipe_velocity_check: OK
channel_section_m: 0.30x0.30
channel_capacity_lps: 102.04
channel_normal_depth_m: 0.0666
channel_freeboard_m: 0.2334
channel_velocity_m_s: 1.125
channel_froude: 1.392
channel_regime: Supercritical
```

### 3. Generate an AutoCAD `.scr` Drafting Script

```bash
python scripts/cad_script_generator.py -i samples/sample_coordinates.csv -o out/drainage_network.scr --mode 3d
```

Sample output:

```text
Generated AutoCAD 3D script with 7 feature(s) across 5 layer(s) -> out/drainage_network.scr
```

Generated `.scr` excerpt (import inside AutoCAD with the `SCRIPT` command):

```text
; AutoCAD Drafting Script generated by cad_script_generator.py
; Run inside AutoCAD via the SCRIPT command (units: meters).
CMDECHO 0
OSMODE 0
UCS W
-LAYER
M
STORM_JUNCTIONS
C
7
STORM_JUNCTIONS
```

Use `--mode 2d` to emit flat `PLINE` geometry instead of `3DPOLY`.

### 4. Export & Validate EPA SWMM 5.2 `.inp` Tables

**Export CSV tables to a SWMM `.inp` file:**

```bash
python scripts/swmm_inp_helper.py export \
  --junctions samples/sample_junctions.csv \
  --conduits samples/sample_conduits.csv \
  --subcatchments samples/sample_catchments.csv \
  -o out/sample_network.inp
```

Sample output:

```text
Exported SWMM .inp (4 nodes, 3 conduits, 5 subcatchments) -> out/sample_network.inp
```

**Validate topology, slopes, and crown-vs-rim clearances:**

```bash
python scripts/swmm_inp_helper.py validate -i out/sample_network.inp
```

Sample output:

```text
SWMM Validation (PASS): 4 nodes, 3 conduits, 5 subcatchments | Errors: 0, Warnings: 0
```

Add `--json` to emit a machine-readable validation report for CI pipelines.

---

## Running Automated Verification Tests

Run the built-in `unittest` suite to verify coordinate projection, Rational/Manning hydraulic equations, CAD script generation, SWMM validation rules, and script portability:

```bash
python -m unittest discover -s tests -v
```

---

## Contributing

Contributions, bug reports, and hydraulic/CAD extensions are welcome:

1. Fork the repository and create a feature branch (`git checkout -b feat/your-feature`).
2. Keep scripts portable (use relative paths via `argparse` and avoid platform-specific hardcoded paths).
3. Add or update unit tests in `tests/` covering new calculations or edge cases.
4. Run `python -m unittest discover -s tests -v` and confirm all tests pass before opening a pull request.

---

## License

This project is licensed under the [MIT License](LICENSE).
