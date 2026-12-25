"""Run local photogrammetry and export one mesh for viewing and slicing."""
import argparse
import io
import json
import math
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from numbers import Real
from pathlib import Path
from threading import Event, Timer

import numpy as np
import trimesh
from PIL import Image
from pxr import Usd, UsdGeom
from scipy.spatial import QhullError

from mesh_repair import MAX_REPAIR_MM, Boundary, inspect_boundaries

ROOT = Path(__file__).resolve().parent
ENGINE = ROOT / ".build" / "imagestostl-capture"
SAMPLE = ROOT / "samples" / "ceramic-marker"
MIN_PHOTOS, MAX_PHOTOS = 8, 80
IMAGE_FORMATS = {"JPEG": ".jpg", "PNG": ".png"}
MIB = 1024 * 1024
TIME_LIMIT_SECONDS = 30 * 60


class ReconstructionError(Exception):
    """An error that can be shown to the person running the app."""


@dataclass(frozen=True)
class MeshStats:
    vertices: int
    triangles: int
    dimensions_mm: tuple[float, float, float]
    components: int
    boundary_edges: int
    nonmanifold_edges: int
    closed_volume: bool


@dataclass(frozen=True)
class Calibration:
    # The two positions refer to the pre-calibration STL, in Z-up millimetres.
    points_mm: tuple[tuple[float, float, float], ...]
    distance_mm: float
    reference_mm: float
    scale_factor: float
    previous_dimensions_mm: tuple[float, float, float]

    @property
    def longest_mm(self):
        return max(self.previous_dimensions_mm) * self.scale_factor

    @property
    def target_dimensions_mm(self):
        # A two-point measurement can also be made after independent axis sizing.
        return tuple(side * self.scale_factor for side in self.previous_dimensions_mm)


@dataclass(frozen=True)
class AxisCalibration:
    previous_dimensions_mm: tuple[float, float, float]
    target_dimensions_mm: tuple[float, float, float]
    scale_factors: tuple[float, float, float]

    @property
    def longest_mm(self):
        return max(self.target_dimensions_mm)


@dataclass(frozen=True)
class MeshReport(MeshStats):
    photos: int
    skipped_photos: int
    before: MeshStats
    repair_limit_mm: float | None
    aligned: bool
    holes_filled: int
    boundaries: list[Boundary]
    calibration: Calibration | AxisCalibration | None = None


@dataclass(frozen=True)
class Scan:
    mesh: trimesh.Trimesh
    photos: int
    skipped_photos: int


def stage_photos(photos, directory):
    if not MIN_PHOTOS <= len(photos) <= MAX_PHOTOS:
        raise ReconstructionError(f"Choose {MIN_PHOTOS}–{MAX_PHOTOS} overlapping JPEG or PNG photos.")
    total = 0
    for i, photo in enumerate(photos):
        path = Path(photo)
        try:
            size = path.stat().st_size
            total += size
            if size > 24 * MIB or total > 400 * MIB:
                raise ReconstructionError("Use photos under 24 MB each and 400 MB total.")
            with Image.open(path) as image:
                suffix = IMAGE_FORMATS.get(image.format)
                if not suffix:
                    raise ReconstructionError(f"Photo {i + 1} needs to be a JPEG or PNG.")
                if min(image.size) < 512 or max(image.size) > 8192 or math.prod(image.size) > 40_000_000:
                    raise ReconstructionError(f"Photo {i + 1} needs sides of 512–8,192 px and at most 40 megapixels.")
                # Pillow checks PNG checksums in verify(), but JPEG needs a full decode.
                if image.format == "JPEG":
                    image.load()
                else:
                    image.verify()
            shutil.copyfile(path, directory / f"photo-{i:03d}{suffix}")
        except (OSError, SyntaxError, Image.DecompressionBombError) as error:
            raise ReconstructionError(f"Photo {i + 1} is unreadable. Re-export it as JPEG or PNG.") from error


def capture(directory, model, progress):
    if not ENGINE.is_file():
        raise ReconstructionError("Build the local engine first with ./scripts/build_engine.sh.")
    expired = Event()
    errors = []
    skipped = 0
    with (model.parent / "capture.log").open("w+") as log, subprocess.Popen(
        [str(ENGINE), str(directory), str(model)], stdout=subprocess.PIPE, stderr=log,
        text=True, encoding="utf-8", errors="replace",
    ) as process:
        def stop():
            if process.poll() is None:
                expired.set()
                process.kill()

        timer = Timer(TIME_LIMIT_SECONDS, stop)
        timer.daemon = True
        timer.start()
        try:
            for line in process.stdout:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if "error" in event:
                    errors.append(event["error"])
                elif "fraction" in event:
                    progress(event["fraction"], event["stage"])
                    skipped = event.get("skipped", skipped)
            status = process.wait()
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()

    if expired.is_set():
        raise ReconstructionError("Reconstruction timed out. Try fewer photos with good overlap.")
    if status or not model.is_file():
        detail = errors[-1] if errors else "Object Capture stopped without a model."
        raise ReconstructionError(f"{detail} Try sharp, overlapping photos of a textured object.")
    return skipped


def load_mesh(model):
    stage = Usd.Stage.Open(str(model))
    if not stage:
        raise ReconstructionError("The reconstructed model could not be opened.")
    transforms = UsdGeom.XformCache()
    parts = []
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        if mesh.ComputeVisibility() == UsdGeom.Tokens.invisible or mesh.ComputePurpose() in (
            UsdGeom.Tokens.guide, UsdGeom.Tokens.proxy,
        ):
            continue
        points = np.asarray(mesh.GetPointsAttr().Get(), dtype=np.float64)
        counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
        if not len(counts):
            continue
        if not np.all(counts == 3):
            raise ReconstructionError("Object Capture returned unsupported polygon faces.")
        faces = np.asarray(mesh.GetFaceVertexIndicesAttr().Get(), dtype=np.int64).reshape(-1, 3)
        matrix = np.asarray(transforms.GetLocalToWorldTransform(prim))
        vertices = points @ matrix[:3, :3] + matrix[3, :3]
        flip = (mesh.GetOrientationAttr().Get() == UsdGeom.Tokens.leftHanded) != (np.linalg.det(matrix[:3, :3]) < 0)
        parts.append(trimesh.Trimesh(vertices=vertices, faces=faces[:, ::-1] if flip else faces, process=False))
    if not parts:
        raise ReconstructionError("Object Capture returned no visible mesh.")
    mesh = trimesh.util.concatenate(parts)
    if UsdGeom.GetStageUpAxis(stage) == UsdGeom.Tokens.y:
        mesh.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (1, 0, 0)))
    return mesh


def validate_settings(size_mm, repair_mm):
    if size_mm is None or not math.isfinite(size_mm) or not 1 <= size_mm <= 1000:
        raise ReconstructionError("Longest side must be between 1 and 1,000 mm.")
    if repair_mm is not None and (not math.isfinite(repair_mm) or not 0.1 <= repair_mm <= MAX_REPAIR_MM):
        raise ReconstructionError(f"Maximum hole span must be between 0.1 and {MAX_REPAIR_MM} mm.")


def _validate_axes(targets, *, allow_blanks=True):
    if not isinstance(targets, (list, tuple)) or len(targets) != 3 or all(t is None for t in targets):
        raise ReconstructionError("Enter at least one measured axis dimension.")
    for axis, value in zip("XYZ", targets):
        if allow_blanks and value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, Real) or not 0 < value <= 1000:
            raise ReconstructionError(f"{axis} must be greater than 0 and at most 1,000 mm.")


def calibrate_axes(previous, targets):
    """Fit known STL bounding dimensions. Empty axes retain their displayed size."""
    _validate_axes(targets)
    previous = tuple(float(x) for x in previous)
    if len(previous) != 3 or not all(math.isfinite(x) and x > 0 for x in previous):
        raise ReconstructionError("The current model needs three measurable dimensions.")
    dimensions = tuple(old if new is None else float(new) for old, new in zip(previous, targets))
    validate_settings(max(dimensions), None)
    factors = tuple(new / old for old, new in zip(previous, dimensions))
    return AxisCalibration(previous, dimensions, factors)


def calibrate(mesh, picks, reference_mm, *, original_faces):
    """Validate two browser hits on the current STL, then compute one uniform scale."""
    if (isinstance(reference_mm, bool) or not isinstance(reference_mm, Real)
            or not 0 < reference_mm <= 2000):
        raise ReconstructionError("Enter a positive reference distance in millimetres.")
    reference_mm = float(reference_mm)
    if not isinstance(picks, list) or len(picks) != 2:
        raise ReconstructionError("Select two points on the model.")
    points = []
    span = float(mesh.extents.max())
    for pick in picks:
        face = pick.get("face") if isinstance(pick, dict) else None
        if type(face) is not int or not 0 <= face < len(mesh.faces):
            raise ReconstructionError("Select both points again on the current preview.")
        if face >= original_faces:
            raise ReconstructionError("Choose points on the original surface, outside the added patches.")
        xyz = pick.get("point")
        if (not isinstance(xyz, list) or len(xyz) != 3
                or any(isinstance(x, bool) or not isinstance(x, Real) or not -2000 <= x <= 2000 for x in xyz)):
            raise ReconstructionError("Invalid point. Select both points again.")
        # Undo the Z-up to Y-up rotation used to export the browser GLB.
        point = np.array([xyz[0], -xyz[2], xyz[1]])
        nearest = trimesh.triangles.closest_point(mesh.triangles[[face]], point[None, :])[0]
        if np.linalg.norm(point - nearest) > span * 1e-5:
            raise ReconstructionError("That point is off the current surface. Pick the points again.")
        points.append(tuple(float(x) for x in nearest))
    distance = float(np.linalg.norm(np.subtract(*points)))
    if distance < span * 1e-4:
        raise ReconstructionError("Choose two distinct points farther apart.")
    result = Calibration(tuple(points), distance, reference_mm, reference_mm / distance,
                         tuple(float(x) for x in mesh.extents))
    if not 1 <= result.longest_mm <= 1000:
        raise ReconstructionError("Calibration would put the longest side outside 1–1,000 mm.")
    return result


def _prepare_mesh(mesh, size_mm, align):
    if not len(mesh.faces) or not np.isfinite(mesh.vertices).all():
        raise ReconstructionError("The reconstructed mesh has empty or invalid geometry.")
    # A second export always starts from the same unscaled, unpatched scan.
    mesh = mesh.copy()
    if align:
        try:
            transform, _ = trimesh.bounds.oriented_bounds(mesh, angle_digits=2)
        except (ValueError, QhullError) as error:
            raise ReconstructionError("Cannot fit a box around this mesh. Try disabling alignment.") from error
        # Put the longest extent on X and shortest on Z without reflecting the mesh.
        transform[[0, 2]] = transform[[2, 0]]
        transform[1] *= -1
        mesh.apply_transform(transform)
    span = float(mesh.extents.max())
    if not math.isfinite(span) or span <= 0:
        raise ReconstructionError("The reconstructed mesh has no measurable size.")
    mesh.apply_scale(size_mm / span)
    mesh.process(validate=True)
    if not len(mesh.faces) or not np.all(mesh.extents > 0):
        raise ReconstructionError("The reconstruction is flat or contains no usable triangles.")
    translation = -mesh.bounds.mean(axis=0)
    translation[2] = -mesh.bounds[0, 2]
    mesh.apply_translation(translation)
    return mesh


def _measure(mesh):
    incidence = np.bincount(mesh.edges_unique_inverse)
    return MeshStats(
        len(mesh.vertices), len(mesh.faces), tuple(float(x) for x in mesh.extents),
        int(mesh.body_count), int(np.count_nonzero(incidence == 1)), int(np.count_nonzero(incidence > 2)),
        bool(mesh.is_volume),
    )


def _stl_roundtrip(mesh):
    # Compare the exact float32 geometry a slicer receives, including any welded vertices.
    data = mesh.export(file_type="stl")
    reloaded = trimesh.load_mesh(io.BytesIO(data), file_type="stl")
    return data, reloaded, _measure(reloaded)


def export_mesh(mesh, output, size_mm, photos, skipped, *, repair_mm=None, align=False, calibration=None,
                dimensions_mm=None):
    if dimensions_mm is not None and calibration is not None:
        raise ReconstructionError("Apply one calibration at a time.")
    if calibration is not None:
        size_mm = calibration.longest_mm
    validate_settings(size_mm, repair_mm)
    mesh = _prepare_mesh(mesh, size_mm, align)
    if dimensions_mm is not None:
        calibration = calibrate_axes(mesh.extents, dimensions_mm)
    if calibration is not None:
        # Scaling in the final STL frame keeps XY centered and the bed at Z=0.
        # Rebuild to recompute normals from the stretched faces before STL export.
        targets = np.asarray(calibration.target_dimensions_mm)
        vertices = mesh.vertices * (targets / mesh.extents)
        mesh = trimesh.Trimesh(vertices=vertices, faces=mesh.faces, process=False)
    original, mesh, before = _stl_roundtrip(mesh)
    if calibration is not None and (
            not np.allclose(before.dimensions_mm, targets, rtol=1e-6, atol=0)
            or not mesh.nondegenerate_faces().all()):
        raise ReconstructionError("The STL lost geometry at this scale. Check the target dimensions.")
    patched, boundaries = inspect_boundaries(mesh, repair_mm)
    filled = [b for b in boundaries if b.action == "filled"]
    if filled:
        data, mesh, after = _stl_roundtrip(patched)
        if (after.boundary_edges != before.boundary_edges - sum(b.edges for b in filled)
                or after.nonmanifold_edges != before.nonmanifold_edges
                or after.components != before.components or after.dimensions_mm != before.dimensions_mm
                or after.vertices != len(patched.vertices) or not mesh.is_winding_consistent
                or not mesh.nondegenerate_faces().all()
                or (after.boundary_edges == 0 and not after.closed_volume)):
            raise ReconstructionError("The patch failed validation. Reduce the hole limit or turn repair off.")
    else:
        data, after = original, before

    report = MeshReport(**asdict(after), photos=photos, skipped_photos=skipped, before=before,
                        repair_limit_mm=repair_mm, aligned=align, holes_filled=len(filled),
                        boundaries=boundaries, calibration=calibration)
    output.mkdir(parents=True, exist_ok=True)
    (output / "model.stl").write_bytes(data)
    if repair_mm is not None:
        (output / "original.stl").write_bytes(original)
    (output / "diagnostics.json").write_text(json.dumps(asdict(report), indent=2) + "\n", encoding="utf-8")
    # STL is Z-up for slicers. glTF is Y-up for the browser.
    mesh.apply_transform(trimesh.transformations.rotation_matrix(-math.pi / 2, (1, 0, 0)))
    mesh.visual.face_colors = [63, 143, 137, 255]
    if filled:
        # Color the added faces and their rims in the preview only.
        colors = mesh.visual.vertex_colors.copy()
        colors[mesh.faces[before.triangles:].ravel()] = [255, 137, 52, 255]
        mesh.visual.vertex_colors = colors
    mesh.export(output / "model.glb")
    return report


def scan_photos(photos, progress):
    with tempfile.TemporaryDirectory(prefix="imagestostl-") as work:
        directory = Path(work) / "photos"
        directory.mkdir()
        progress(0, "Checking photos")
        stage_photos(photos, directory)
        model = Path(work) / "capture.usdz"
        skipped = capture(directory, model, progress)
        return Scan(load_mesh(model), len(photos), skipped)


def reconstruct(photos, output, size_mm, progress=lambda fraction, stage: None, *, repair_mm=None, align=False,
                dimensions_mm=None):
    if dimensions_mm is not None:
        _validate_axes(dimensions_mm, allow_blanks=False)
        size_mm = max(dimensions_mm)
    validate_settings(size_mm, repair_mm)
    scan = scan_photos(photos, progress)
    report = export_mesh(scan.mesh, output, size_mm, scan.photos, scan.skipped_photos,
                         repair_mm=repair_mm, align=align, dimensions_mm=dimensions_mm)
    progress(1, "Export ready")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photos", type=Path, help="directory of JPEG or PNG photos")
    parser.add_argument("--output", required=True, type=Path, help="new directory for the STL and GLB")
    sizing = parser.add_mutually_exclusive_group()
    sizing.add_argument("--size-mm", type=float, default=60, help="longest side in millimetres (default 60)")
    sizing.add_argument("--dimensions-mm", type=float, nargs=3, metavar=("X", "Y", "Z"),
                        help="set bounding dimensions independently in STL axes after optional alignment")
    parser.add_argument("--repair-mm", type=float, metavar="SPAN",
                        help=f"opt in to filling small openings up to SPAN mm across (0.1–{MAX_REPAIR_MM})")
    parser.add_argument("--align", action="store_true", help="align the fitted box with its shortest side upright")
    args = parser.parse_args()
    if not args.photos.is_dir():
        parser.error("photos must be an existing directory")
    if args.output.exists():
        parser.error("output must be a new directory")
    photos = sorted(p for p in args.photos.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
    last_stage = None

    def print_stage(fraction, stage):
        nonlocal last_stage
        if stage != last_stage and fraction < 1:
            print(stage, flush=True)
            last_stage = stage

    try:
        # Publish all files together on the destination filesystem.
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=args.output.parent) as work:
            staged = Path(work) / "result"
            report = reconstruct(
                photos, staged, args.size_mm, print_stage,
                repair_mm=args.repair_mm, align=args.align, dimensions_mm=args.dimensions_mm,
            )
            if args.output.exists():
                parser.error("output must be a new directory")
            staged.rename(args.output)
    except OSError as error:
        parser.exit(1, f"Reconstruction failed: {error}. Check permissions and free space.\n")
    except ReconstructionError as error:
        parser.exit(1, f"{error}\n")
    print("Export ready")
    print(json.dumps(asdict(report), indent=2))


if __name__ == "__main__":
    main()
