"""Local image-to-mesh studio."""
import argparse
import json
import logging
import os
import tempfile
from dataclasses import dataclass
from html import escape
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import gradio as gr
import trimesh
from gradio.route_utils import API_PREFIX, BUILD_PATH_LIB

from mesh_repair import DEFAULT_REPAIR_MM, MAX_REPAIR_MM
from reconstruction import (ROOT, SAMPLE, AxisCalibration, MeshReport, ReconstructionError, Scan,
                            calibrate, calibrate_axes, export_mesh, scan_photos, validate_settings)

STYLE = ROOT / "style.css"
HEADER = """
<header class="studio-header">
  <div class="identity"><span class="brand-mark" aria-hidden="true">◇</span><span>ImagesToSTL</span></div>
  <div class="local-indicator"><span aria-hidden="true"></span> On-device processing</div>
</header>
<div class="intro">
  <h1>Turn photos into a 3D mesh.</h1>
  <p>Reconstruct an object from overlapping photos, inspect the result, and export it for your slicer.</p>
</div>
"""
READY = '<p class="studio-status" role="status">Sample photo · Ceramic marker <span>32 rendered views included</span></p>'
WORKING = '<p class="studio-status" role="status">Reconstruction in progress. This can take several minutes.</p>'


@dataclass(frozen=True)
class Export:
    scan: Scan
    report: MeshReport
    stl: str
    revision: str
    original_size: float


def viewer_module():
    # Reuse the offline Babylon viewer shipped with the pinned Gradio package.
    for asset in Path(BUILD_PATH_LIB).glob("lib-*.js"):
        if b" as CreateViewerForCanvas" in asset.read_bytes():
            return f"/assets/{asset.name}"
    raise RuntimeError("Gradio's 3D viewer was not found. Install the pinned requirements.")


def file_url(path):
    return f"{API_PREFIX}/file={quote(str(path))}"


def report_html(report):
    size = " × ".join(f"{axis:.2f}" for axis in report.dimensions_mm)
    quality = "Closed surface" if report.closed_volume else "Mesh needs inspection"
    if report.components > 1:
        quality += f" · {report.components} parts. Check for stray geometry."
    photos = f"{report.photos} photos"
    if report.skipped_photos:
        photos += f" · {report.skipped_photos} skipped or rejected"
    html = [f'<div class="studio-status" role="status"><strong>{quality}</strong>'
            f'<span>{size} mm · {photos}</span>']
    if isinstance(report.calibration, AxisCalibration):
        changes = " · ".join(f"{axis} {factor:.5f}×"
                             for axis, factor in zip("XYZ", report.calibration.scale_factors))
        html.append(f'<span class="calibrated">Axis calibration · {changes}</span>')
    elif report.calibration:
        c = report.calibration
        html.append(f'<span class="calibrated">Calibrated · {c.distance_mm:.2f} → {c.reference_mm:g} mm'
                    f' · {c.scale_factor:.5f}× on all axes</span>')
    if report.repair_limit_mm is None:
        html.append(f'<span>{report.triangles:,} triangles · {report.boundary_edges:,} boundary edges · '
                    f'{report.nonmanifold_edges:,} non-manifold edges</span>')
    else:
        filled = report.holes_filled
        html.append(f'<span>Filled {filled} {"hole" if filled == 1 else "holes"} · '
                    f'{report.repair_limit_mm:g} mm limit</span>')
        if filled:
            html.append('<span class="patch-key">Repaired areas in orange</span>')
        html.append('<table class="comparison"><thead><tr><th scope="col">Mesh check</th>'
                    '<th scope="col">Before</th><th scope="col">After</th></tr></thead><tbody>')
        for label, name in (("Closed volume", "closed_volume"), ("Boundary edges", "boundary_edges"),
                            ("Non-manifold edges", "nonmanifold_edges"), ("Parts", "components"),
                            ("Triangles", "triangles")):
            html.append(f'<tr><th scope="row">{label}</th>')
            for stats in (report.before, report):
                value = getattr(stats, name)
                if isinstance(value, bool):
                    value = "Yes" if value else "No"
                else:
                    value = f"{value:,}"
                html.append(f"<td>{value}</td>")
            html.append("</tr>")
        html.append("</tbody></table>")
    if report.boundaries:
        examples = []
        for boundary in report.boundaries[:4]:
            span = f"{boundary.span_mm:.2f} mm" if boundary.span_mm is not None else f"{boundary.edges} edges"
            examples.append(f"{span} ({boundary.action})")
        if len(report.boundaries) > 4:
            examples.append(f"+{len(report.boundaries) - 4} more in the report")
        html.append('<span>Original openings · ' + " · ".join(examples) + "</span>")
    if not report.closed_volume:
        html.append('<strong class="studio-error">Check the remaining defects in your slicer.</strong>')
    return "".join(html) + "</div>"


def create_app():
    sample_photos = sorted(SAMPLE.glob("*.jpg"))
    cover = SAMPLE / "view-14.jpg"

    def empty_result(status, scan=None):
        return (scan, None, gr.update(value=None, interactive=False), gr.update(value=None, visible=False),
                gr.update(value=None, visible=False), status, gr.update(interactive=scan is not None), gr.skip())

    def run(scan, photos, size, align, repair, limit, progress, calibration=None, original_size=None):
        try:
            repair_mm = limit if repair else None
            if repair and limit is None:
                raise ReconstructionError("Enter a maximum hole span or turn repair off.")
            validate_settings(size, repair_mm)
            if scan is None:
                scan = scan_photos(photos or [], lambda step, stage: progress(step, desc=stage))
            progress(0.94, desc="Inspecting the STL")
            with tempfile.TemporaryDirectory(prefix="imagestostl-export-") as job:
                out = Path(job)
                report = export_mesh(scan.mesh, out, size, scan.photos, scan.skipped_photos,
                                     repair_mm=repair_mm, align=align, calibration=calibration)

                def cache(name):
                    # Gradio tracks component caches for cleanup, including the GLB linked in JSON.
                    return preview.move_resource_to_block_cache(out / name)

                current = Export(scan, report, cache("model.stl"), uuid4().hex,
                                 original_size if calibration else size)
                model = json.dumps(dict(url=file_url(cache("model.glb")), revision=current.revision,
                                        calibrated=calibration is not None, aligned=align,
                                        dimensions=report.dimensions_mm, originalFaces=report.before.triangles))
                return (current, model, gr.update(value=current.stl, interactive=True),
                        gr.update(value=cache("original.stl") if repair else None, visible=repair),
                        gr.update(value=cache("diagnostics.json"), visible=True), report_html(report),
                        gr.update(interactive=True), round(calibration.longest_mm, 6) if calibration else size)
        except ReconstructionError as error:
            message = escape(str(error))
        except Exception:
            logging.exception("Export failed")
            message = "Export failed. Check the local terminal for details."
        if calibration:
            raise gr.Error(message)
        return empty_result(f'<p class="studio-status studio-error" role="alert">{message}</p>', scan)

    def build_photos(photos, size, align, repair, limit, progress=gr.Progress()):
        return run(None, photos, size, align, repair, limit, progress)

    def run_sample(size, align, repair, limit, progress=gr.Progress()):
        return run(None, sample_photos, size, align, repair, limit, progress)

    def update_export(current, size, align, repair, limit, progress=gr.Progress()):
        if current is None:
            return empty_result('<p role="alert">Reconstruct the photos again to start a new session.</p>')
        if isinstance(current, Scan):
            return run(current, None, size, align, repair, limit, progress)
        calibration = current.report.calibration
        if calibration and (align != current.report.aligned or size != round(calibration.longest_mm, 6)):
            calibration = None
        return run(current.scan, None, size, align, repair, limit, progress, calibration, current.original_size)

    def apply_calibration(current, size, align, repair, limit, event: gr.EventData, progress=gr.Progress()):
        if not isinstance(current, Export) or event.revision != current.revision:
            raise gr.Error("The preview changed. Calibrate the current model again.")
        if align != current.report.aligned:
            raise gr.Error("Use Update export to apply the new alignment first.")
        if event.action == "reset":
            return run(current.scan, None, current.original_size, current.report.aligned, repair, limit, progress)
        if size is None or abs(size - max(current.report.dimensions_mm)) > 0.0001:
            raise gr.Error("Use Update export for the new size before calibrating.")
        try:
            if event.action == "axes":
                calibration = calibrate_axes(current.report.dimensions_mm, event.dimensions)
            elif event.action == "apply":
                calibration = calibrate(trimesh.load_mesh(current.stl), event.points, event.reference,
                                        original_faces=current.report.before.triangles)
            else:
                raise ReconstructionError("Unknown calibration method.")
        except ReconstructionError as error:
            raise gr.Error(str(error)) from error
        return run(current.scan, None, size, align, repair, limit, progress, calibration, current.original_size)

    def clear_preview():
        return empty_result(WORKING)

    with gr.Blocks(title="ImagesToSTL", analytics_enabled=False, delete_cache=(3600, 86400)) as studio:
        scan = gr.State(time_to_live=3600)
        gr.HTML(HEADER)
        with gr.Row(elem_id="studio-workspace"):
            with gr.Column(scale=4, min_width=290, elem_classes=["studio-panel", "controls-panel"]):
                gr.Markdown("## Photos")
                files = gr.File(label="Object photos", file_count="multiple", file_types=[".jpg", ".jpeg", ".png"],
                                type="filepath", height=130, elem_id="photo-upload")
                gr.Markdown("Use 8–80 overlapping JPEG or PNG photos. Keep the object still and walk around it.",
                            elem_classes="capture-tip")
                with gr.Row():
                    build = gr.Button("Reconstruct", variant="primary", elem_id="reconstruct", min_width=130)
                    sample = gr.Button("Run sample", elem_id="run-sample", min_width=120)
                gr.Markdown("## Export settings", elem_id="export-title")
                size = gr.Number(value=60, label="Longest side (mm)", minimum=1, maximum=1000,
                                 elem_id="size-mm")
                align = gr.Checkbox(label="Align to fitted box", value=False,
                                    info="Lay the widest face of the bounding box on the bed.")
                repair = gr.Checkbox(label="Repair small holes", value=False, elem_id="repair",
                                     info="Only fill simple gaps. Check for intentional openings.")
                limit = gr.Slider(0.1, MAX_REPAIR_MM, value=DEFAULT_REPAIR_MM, step=0.1, visible=False,
                                  label="Maximum hole span (mm)", elem_id="repair-limit")
                repair.change(lambda checked: gr.update(visible=checked), repair, limit, queue=False,
                              api_visibility="private")
                update = gr.Button("Update export", interactive=False, elem_id="update-export")
                gr.Markdown("Reapply settings to the last scan without processing the photos again.",
                            elem_classes="capture-tip")
            with gr.Column(scale=7, min_width=290, elem_classes=["studio-panel", "preview-panel"]):
                gr.Markdown("## 3D preview")

                preview = gr.HTML(
                    html_template=(ROOT / "viewer.html").read_text(),
                    js_on_load=(ROOT / "viewer.js").read_text(),
                    viewer_url=viewer_module(), cover_url=file_url(studio.move_resource_to_block_cache(cover)),
                    apply_default_css=False, elem_id="viewer",
                )
                status = gr.HTML(READY, elem_id="diagnostics")
                with gr.Row():
                    download = gr.DownloadButton("Download STL", interactive=False, elem_id="stl-download",
                                                 variant="primary", min_width=135)
                    original = gr.DownloadButton("Original STL", visible=False, min_width=120)
                    diagnostics = gr.DownloadButton("Report (JSON)", visible=False, min_width=130)

        outputs = [scan, preview, download, original, diagnostics, status, update, size]
        settings = [size, align, repair, limit]
        job_options = dict(concurrency_id="object-capture", concurrency_limit=1, show_progress_on=status)
        build.click(clear_preview, outputs=outputs, queue=False, api_visibility="private").then(
            build_photos, [files, *settings], outputs, api_name="reconstruct", **job_options)
        sample.click(clear_preview, outputs=outputs, queue=False, api_visibility="private").then(
            run_sample, settings, outputs, api_name="sample", **job_options)
        update.click(update_export, [scan, *settings], outputs, api_name="update_export", **job_options)
        preview.click(apply_calibration, [scan, *settings], outputs, api_visibility="private", **job_options)
    return studio


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=7860)
    args = parser.parse_args()
    # Ctrl+C can return from launch before Gradio's lifespan cleanup runs.
    # Own only this process's files, even when multiple apps share a cache root.
    parent = os.environ.get("GRADIO_TEMP_DIR") or None
    if parent:
        Path(parent).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="imagestostl-cache-", dir=parent) as cache:
        os.environ["GRADIO_TEMP_DIR"] = cache
        create_app().queue(max_size=8).launch(
            server_name="127.0.0.1", server_port=args.port, share=False, max_file_size="24mb",
            theme=gr.themes.Base(primary_hue="teal", neutral_hue="slate", font="system-ui"), css_paths=STYLE,
            footer_links=[],
        )
