# ImagesToSTL

[![macOS 14 or later, Object Capture required](https://img.shields.io/badge/macOS-14%2B-155e59)](#quick-start)
[![Tests](https://github.com/bousborne/ImagesToSTL/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/bousborne/ImagesToSTL/actions/workflows/tests.yml)

For makers preparing a print, ImagesToSTL turns overlapping photos into a scaled STL on your Mac. Inspect the mesh in a browser, calibrate it against a known measurement and download the STL, GLB preview and JSON report.

**Try Run sample.** One run with the 32 bundled ceramic marker renders produced a closed mesh with 14,200 triangles. Its STL measured 43.27 × 60.00 × 41.49 mm. We set the longest side to 60 mm. This checks export scale, not physical accuracy. Each reconstruction can differ.

![ImagesToSTL with an orange repair on a scanned box and a comparison showing 10 boundary edges reduced to zero](docs/preview.png)

The screenshots in this guide show reconstructions from [YCB cracker box photos](https://ycb-benchmarks.s3.amazonaws.com/index.html) by Calli et al. ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). The orange area marks a patch added by ImagesToSTL.

## Quick start

You'll need macOS 14 or newer, Python 3.12, Xcode or its command-line tools with the macOS SDK, and a Mac that supports [RealityKit Object Capture](https://developer.apple.com/documentation/realitykit/photogrammetrysession/issupported). Use a WebGL browser for interactive calibration. The build script checks Object Capture support. If it reports an unsupported Mac, use a supported Mac for reconstruction. The synthetic tests below run without capture hardware.

Run these commands from the project root. If `python3` selects another version or reports missing modules, use the explicit Python 3.12 environment shown here.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./scripts/build_engine.sh
.venv/bin/python app.py
```

Open <http://127.0.0.1:7860> and choose **Run sample**, or add your own photos and choose **Reconstruct**. Drag to orbit the preview and scroll or pinch to zoom. Choose **Download STL** when the result is ready.

Object Capture can produce different meshes from the same photos, even with the sample. If you see **Mesh needs inspection**, check the reported openings and review [repair options](#size-and-repair) before slicing.

For a quick calibration check, choose **Set X, Y, Z**, enter **48** for X and leave Y and Z blank. Choose **Apply dimensions**, download the STL and reopen it in your slicer. Expect X to measure 48 mm and the other two dimensions to match your first export. Choose **Reset scale** to restore the first size.

To see input validation, choose **Reconstruct** with no photos. Expect a request for 8–80 photos. Start again with **Run sample**. If a photo is unreadable, re-export the numbered file as JPEG or PNG. If the engine is missing, run `./scripts/build_engine.sh` before retrying.

Save any downloads you want to keep before stopping the server with Ctrl+C. Each launch uses its own temporary cache under the system temp directory or `GRADIO_TEMP_DIR`. Normal shutdown removes that cache. Gradio also checks hourly for cached files older than 24 hours. A forced termination may leave files behind. Closing the browser tab leaves the local server running.

## Calibrate individual axes

Use **Set X, Y, Z** when you know the outside dimensions along one or more axes. This is optional. The default export preserves proportions.

1. Check orientation first. For a tilted box, choose **Align to fitted box** and **Update export**. The longest side starts along X, the middle along Y and the shortest along Z. Z is upright in the slicer.
2. Choose **Set X, Y, Z**. Enter the desired dimensions in millimetres. Leave any unknown axis blank to keep its current size. The panel shows the percentage change for each axis and the proposed size.
3. Choose **Apply dimensions**. Inspect the preview and the updated repair report, then choose **Download STL**. **Reset scale** returns to the starting size and proportions.

Different scale factors change the shape of the model. A circular hole can become oval. Use two-point calibration when preserving proportions matters. Applying two-point calibration after axis sizing scales the adjusted proportions uniformly. Changing the longest side or alignment manually and choosing **Update export** clears the calibration.

![ImagesToSTL showing the proposed X, Y and Z dimensions of the YCB cracker box before applying them](docs/axis-calibration.png)

## Calibrate with two points

Use this when you can measure the distance between two landmarks on the object. Choose widely spaced points on the original surface. A ruler or caliper measurement should follow a straight line between the landmarks, even on a curved object.

1. Reconstruct the object. If you changed its size or alignment, choose **Update export** first.
2. Choose **Calibrate with two points**. Tap the mesh for A, rotate the model if needed, then tap for B. You can also select a camera view and use **Pick center** for either point.
3. Enter the **Known distance (mm)** at the desired print scale. Review all three projected dimensions before choosing **Apply calibration**.
4. Inspect the new diagnostics and download the STL. **Reset scale** restores the starting size without another reconstruction.

The preview uses the 3D distance between surface hits. Every axis scales by the known distance divided by that measured distance. Calibration preserves proportions, so check a second dimension independently. Repair runs again at the new size. A gap may cross the repair threshold, and added patch faces cannot serve as landmarks.

The JSON report records the original picks in Z-up STL coordinates, previous dimensions, reference length and scale factor. For axis sizing it records previous dimensions, target dimensions and three scale factors in X, Y, Z order. The interactive picker uses the local WebGL viewer bundled with the pinned Gradio version.

![Two points selected on opposite faces of a YCB cracker box, with the proposed dimensions shown before applying the scale](docs/calibration.png)

## Size and repair

- Set **Longest side (mm)** to a known measurement. Scaling preserves proportions. STL has no stored units, so the app exports millimetre coordinates and places the lowest point at Z = 0.
- For a tilted box, enable **Align to fitted box**. This rotates the model before scaling, with the longest extent along X and shortest along Z. Check stability and bed contact in your slicer.
- **Repair small holes** starts off. When enabled, the maximum span starts at 2 mm and can be set from 0.1 to 20 mm. Span is the largest distance between two rim vertices at the chosen export size.
- Choose **Update export** after changing settings. It starts from the last scan, so you can try a smaller limit or turn repair off without processing the photos again. The scan stays in the current browser session for up to an hour after the last export.

Review the before-and-after table, rotate the preview to inspect orange patches, and compare **Download STL** with **Original STL**. Both files use the same orient and scaleation. **Report (JSON)** includes each boundary and the reason it was filled or skipped.

Repair only adds triangles to simple, nearly planar openings with 3–64 boundary edges. It checks winding, nearby faces, and the exported STL's topology. It skips ambiguous gaps and leaves existing vertices in place. An intentional opening can look like missing geometry. Check remaining defects and part fit before printing. These checks cannot rule out every self-intersection.

## Taking photos

- Use 8–80 sharp JPEG or PNG photos. For a first capture, aim for 30–50 views around the object from at least two heights.
- Keep the object fixed and move the camera. Include enough overlap that surface details appear in several adjacent photos. Diffuse lighting and a matte, textured object help.
- Keep details in focus and in frame. Uniform, shiny or transparent surfaces are difficult to reconstruct. The app accepts 512–8,192 px sides, up to 40 megapixels and 24 MB per image, and 400 MB total.
- Check the model for missing areas, stray geometry and orientation in your slicer. Use repair or supports when needed. A closed surface alone does not guarantee a successful print.

If Object Capture rejects a set or produces a poor result, try a smaller set of sharper, more closely spaced views. The reported skipped count reflects the images Object Capture rejected or skipped. It does not measure visual accuracy.

## Command line

The CLI creates `model.stl`, `model.glb` and `diagnostics.json` in a new directory. Add `--repair-mm` to opt in and keep a pre-repair `original.stl`. Use `--align` for fitted-box alignment. Choose either `--size-mm` for uniform scaling or `--dimensions-mm X Y Z` for three independent measurements. The latter uses the STL axes after alignment. The box example assumes you have the photos described below.

```sh
.venv/bin/python reconstruction.py samples/ceramic-marker --output /tmp/marker-reconstruction --size-mm 60
.venv/bin/python reconstruction.py samples/ceramic-marker --output /tmp/marker-checked --size-mm 60 --align --repair-mm 2
.venv/bin/python reconstruction.py /path/to/box-photos --output /tmp/box --align --dimensions-mm 210 158 60
```

## How it works

```text
JPEG/PNG → Swift Object Capture → USD → session mesh
                                           ↓
settings or calibration → orient and scale → inspect and optionally repair
                                           ↓
                                  STL + GLB + JSON
```

The Swift helper runs [Apple Object Capture](https://developer.apple.com/documentation/realitykit/creating-3d-objects-from-photographs) locally and returns progress as JSON lines. Python reads the resulting USD mesh with OpenUSD, resolves its transforms, removes degenerate faces, checks topology, and exports the same geometry as a browser GLB and a slicer STL. The current reconstruction backend is macOS-only.

The [sample set](samples/ceramic-marker/) is synthetic and contains JPEG renders at three camera elevations. It was generated for this project with [the Blender script](scripts/render_sample.py) and is covered by the project's [MIT license](LICENSE). The source mesh is used only when rendering the inputs. Reconstruction takes the JPEG files.

Regenerate the sample with Blender using this command.

```sh
blender -b --python scripts/render_sample.py -- samples/ceramic-marker
```

## What was tested

Run `.venv/bin/python -m unittest discover -s tests -v` locally. GitHub Actions runs the same suite, checks the viewer JavaScript and compiles the Swift helper on macOS for branch pushes and pull requests. The automated tests use synthetic geometry. To check reconstruction on a supported Mac, build the helper and choose **Run sample** in the app.

For a quick geometry check after installing dependencies, run the following from the project root.

```sh
.venv/bin/python -m unittest discover -s tests -p test_reconstruction.py -k MeshTests -v
```

A local run produced this output (timing omitted). The closed box measures 30 × 60 × 90 mm in STL and 30 × 90 × 60 in the Y-up preview. The open fixture removes one triangle, leaving three open edges.

```text
test_open_surface_is_exported_with_a_warning (test_reconstruction.MeshTests.test_open_surface_is_exported_with_a_warning) ... ok
test_stl_is_scaled_and_placed_on_bed_and_glb_matches_geometry (test_reconstruction.MeshTests.test_stl_is_scaled_and_placed_on_bed_and_glb_matches_geometry) ... ok
```

### Earlier validation with real photos

The [YCB Object and Model Set](https://ycb-benchmarks.s3.amazonaws.com/index.html) provides real turntable photos. To repeat the test, use the **Raw RGB** archive for `003_cracker_box` (about 1.5 GB). Select the 24 JPEGs from camera N1 at 15° intervals from 0° through 345°. Use N1, N2 and N3 at the same angles for 72 views. The photos are separate from the bundled sample.

With alignment enabled, the 24-view scan measured 210 × 144.96 × 58.38 mm against [YCB's nominal 210 × 158 × 60 mm](https://www.eng.yale.edu/grablab/pubs/calli_ram2015.pdf#page=8). The 210 mm side set the scale. Width came out 8.3% below nominal and depth 2.7% below. Repair preserved those dimensions at the selected scale.

### Multi-axis calibration check

Two saved captures and a new reconstruction of the same 24 JPEGs all exported at the requested outer dimensions of 210 × 158 × 60 mm. The new scan started at 210 × 144.20 × 58.54 mm. It produced a closed STL without repair. OrcaSlicer 2.5.4 sliced the browser download in strict mode into 300 layers. The mesh inside its 3MF retained the same dimensions. The original capture had a larger opening. At half scale, a 16 mm limit closed the gap and the 105 × 79 × 30 mm STL sliced into 150 layers.

The outer dimensions were inputs. To check repeatability, we also applied the first scan's scale factors to the new scan without fitting them again. With X set to 210 mm, Y measured 157.18 mm and Z measured 60.16 mm. Uneven surfaces remain after scaling. The full-size model measured 205.16, 155.39 and 57.73 mm along lines through the center parallel to X, Y and Z. No physical measurements of those center lines were available.

### Two-point calibration check

Using **Top** and **Bottom**, we picked the centers of the two broad faces and entered 60 mm. This assumes the nominal depth approximates the distance at the chosen points. We kept the 158 mm width out of the calculation.

| Same 24 photos | Before (mm) | After (mm) | Width error |
| --- | --- | --- | --- |
| Saved scan | 210 × 144.96 × 58.38 | 223.29 × 154.13 × 62.07 | −8.26% → −2.45% |
| Fresh reconstruction | 210 × 145.18 × 58.79 | 223.04 × 154.20 × 62.43 | −8.11% → −2.41% |

Width improved, but length became about 6% too large. The faces are uneven, so their overall depth exceeds the distance between the two picked points. Use physical measurements to check parts that must fit together.

On the fresh scan an 8 mm limit closed a 7.38 mm opening. The exported STL sliced in strict mode with 312 layers. The saved scan's opening spanned 31.03 mm after calibration and stayed open at full size. At half scale, using a 30 mm reference and a 16 mm repair limit, it closed and sliced in 155 layers. Both closed exports produced one object with zero additional mesh corrections in OrcaSlicer.

### Other export checks

| Test | Limit | Boundary edges | Result | Sliced layers |
| --- | ---: | ---: | --- | ---: |
| Natural gap on the 24-view scan, scaled to 105 mm | 15 mm | 10 → 0 | Closed a 14.59 mm opening with 10 triangles | 146 |
| Controlled gap on a copy of the closed 72-view scan, 210 mm | 2 mm | 3 → 0 | Restored one deliberately removed 1.71 mm triangle exactly | 291 |
| Bundled ceramic marker, 32 renders, 60 mm | Off | 0 → 0 | Exported a closed mesh in the browser | 211 |

OrcaSlicer 2.5.4 sliced these STLs in strict mode with the Sovol SV08 MAX 0.4 mm profile, 0.20 mm layers and automatic tree supports. Both repaired files produced one object with no further mesh corrections recorded in the 3MF. The 2 mm setting correctly skipped the 14.59 mm gap. Fresh reconstructions can produce different openings, including none. No physical prints were tested.
