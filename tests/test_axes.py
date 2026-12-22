import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import trimesh

from reconstruction import (ReconstructionError, Scan, calibrate, calibrate_axes,
                            export_mesh, reconstruct)


class AxisCalibrationTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.scan = trimesh.creation.box(extents=[25, 60, 10])
        self.scan.apply_transform(trimesh.transformations.rotation_matrix(0.67, [2, 3, 1]))
        self.scan.apply_translation([4, -1, 10])

    def test_axis_sizing_after_alignment_preserves_source_and_matches_preview(self):
        source = self.scan.triangles.copy()
        initial = export_mesh(self.scan, self.root / "start", 120, 24, 0, align=True)
        targets = [70, 80, 22.5]  # Y becomes longest. Do not reorder or realign.
        calibration = calibrate_axes(initial.dimensions_mm, targets)
        out = self.root / "result"
        report = export_mesh(self.scan, out, 120, 24, 0, align=True, calibration=calibration)
        stl = trimesh.load_mesh(out / "model.stl")
        preview = trimesh.load_scene(out / "model.glb")
        np.testing.assert_array_equal(self.scan.triangles, source)
        np.testing.assert_allclose(stl.extents, targets, atol=1e-5)
        np.testing.assert_allclose(stl.bounds[0], [-35, -40, 0], atol=1e-5)
        np.testing.assert_allclose(preview.extents, [70, 22.5, 80], atol=1e-5)
        np.testing.assert_allclose(report.dimensions_mm, targets)
        self.assertTrue(stl.is_volume)
        self.assertEqual(report.boundary_edges, 0)
        info = json.loads((out / "diagnostics.json").read_text())["calibration"]
        self.assertEqual(info["target_dimensions_mm"], targets)
        np.testing.assert_allclose(info["scale_factors"], np.array(targets) / [120, 50, 20])
        self.assertEqual(info["previous_dimensions_mm"], list(initial.dimensions_mm))

    def test_partial_correction_retains_other_axes_and_recomputes_facet_normals(self):
        ball = trimesh.creation.icosphere(subdivisions=2)
        correction = calibrate_axes((60, 60, 60), [None, 40, None])
        self.assertEqual(correction.scale_factors, (1, 2 / 3, 1))
        export_mesh(ball, self.root, 60, 32, 0, calibration=correction)
        stl = trimesh.load_mesh(self.root / "model.stl", process=False)
        np.testing.assert_allclose(stl.extents, [60, 40, 60])
        # Compare the stored binary STL normals to the final triangle winding.
        facet = np.dtype([("normals", "<f4", 3), ("vertices", "<f4", 9), ("attribute", "<u2")])
        records = np.fromfile(self.root / "model.stl", dtype=facet, offset=84)
        expected, valid = trimesh.triangles.normals(stl.triangles)
        self.assertTrue(valid.all())
        np.testing.assert_allclose(records["normals"], expected, atol=1e-5)

    def test_two_point_scaling_keeps_prior_axis_corrections(self):
        axis = calibrate_axes((120, 50, 20), (90, 75, 30))
        start = self.root / "start"
        export_mesh(self.scan, start, 120, 24, 0, align=True, calibration=axis)
        stl = trimesh.load_mesh(start / "model.stl")
        picks = []
        for face in (1, 7):
            x, y, z = stl.triangles_center[face]
            picks.append(dict(face=face, point=[x, z, -y]))
        distance = np.linalg.norm(stl.triangles_center[1] - stl.triangles_center[7])
        two = calibrate(stl, picks, distance / 2, original_faces=len(stl.faces))
        result = export_mesh(self.scan, self.root, 90, 24, 0, align=True, calibration=two)
        np.testing.assert_allclose(result.dimensions_mm, [45, 37.5, 15], atol=1e-5)

    def test_repair_uses_stretched_dimensions(self):
        sphere = trimesh.creation.icosphere(subdivisions=2, radius=3)
        sphere.update_faces(np.arange(len(sphere.faces)) != 0)
        before = export_mesh(sphere, self.root / "start", 6, 24, 0, repair_mm=2)
        self.assertEqual(before.holes_filled, 1)
        correction = calibrate_axes(before.dimensions_mm, [36, None, None])
        after = export_mesh(sphere, self.root, 6, 24, 0, repair_mm=2, calibration=correction)
        self.assertEqual(after.boundaries[0].action, "over limit")
        self.assertEqual(after.boundary_edges, 3)
        self.assertFalse(after.closed_volume)
        np.testing.assert_allclose(after.dimensions_mm, [36, 6, 6])

    def test_invalid_axis_targets_never_run_capture(self):
        with patch("reconstruction.scan_photos") as capture:
            for targets in ([None, None, None], [0, 10, 5], [-1, 2, 3], [10, True, 10],
                            [float("nan"), 1, 1], [1, float("inf"), 3], [10, 20, 1001],
                            [0.1, 0.2, 0.3], [], [1, 2], [1, 2, 3, 4], ["1", 2, 3]):
                with self.subTest(targets=targets), self.assertRaises(ReconstructionError):
                    reconstruct([], self.root, 60, dimensions_mm=targets)
                with self.subTest(targets=targets), self.assertRaises(ReconstructionError):
                    calibrate_axes([60, 40, 20], targets)
            capture.assert_not_called()

    def test_command_line_path_fits_all_three_dimensions(self):
        with patch("reconstruction.scan_photos", return_value=Scan(self.scan, 24, 0)):
            result = reconstruct([], self.root, 60, align=True, dimensions_mm=[210, 158, 60])
        np.testing.assert_allclose(result.dimensions_mm, [210, 158, 60])
        self.assertTrue(result.closed_volume)


if __name__ == "__main__":
    unittest.main()
