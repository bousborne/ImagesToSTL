import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import trimesh

from reconstruction import ReconstructionError, calibrate, export_mesh


def hit(mesh, face, barycentric=(0.2, 0.3, 0.5)):
    """Pick a point inside a face and send it in the same Y-up coordinates as the GLB."""
    x, y, z = np.array(barycentric) @ mesh.triangles[face]
    return {"face": face, "point": [float(x), float(z), float(-y)]}


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = trimesh.creation.box(extents=[25, 60, 10])
        self.source.apply_translation([20, -7, 4])
        self.source.apply_transform(trimesh.transformations.rotation_matrix(0.72, [1, 3, 5]))
        self.initial = export_mesh(self.source, self.root / "before", 120, 24, 0, align=True)
        self.mesh = trimesh.load_mesh(self.root / "before/model.stl")
        self.picks = [hit(self.mesh, 1), hit(self.mesh, 7)]

    def test_two_surface_points_scale_all_axes_and_both_outputs(self):
        reference = 70.5
        c = calibrate(self.mesh, self.picks, reference, original_faces=self.initial.triangles)
        a, b = (np.array(p["point"]) for p in self.picks)
        self.assertAlmostEqual(c.distance_mm, np.linalg.norm(a - b))
        self.assertAlmostEqual(c.scale_factor, reference / np.linalg.norm(a - b))
        out = self.root / "calibrated"
        report = export_mesh(self.source, out, 120, 24, 0, align=True, calibration=c)
        result = trimesh.load_mesh(out / "model.stl")
        preview = trimesh.load_scene(out / "model.glb")
        np.testing.assert_allclose(result.extents, self.mesh.extents * c.scale_factor, atol=0.00001)
        np.testing.assert_allclose(preview.extents, result.extents[[0, 2, 1]], atol=0.00001)
        np.testing.assert_allclose(result.triangles, self.mesh.triangles * c.scale_factor, atol=0.00001)
        self.assertAlmostEqual(result.bounds[0, 2], 0)
        self.assertTrue(result.is_volume)
        self.assertEqual(report.calibration, c)
        saved = json.loads((out / "diagnostics.json").read_text())
        self.assertEqual(saved["calibration"]["reference_mm"], reference)
        self.assertEqual(saved["calibration"]["previous_dimensions_mm"], list(self.mesh.extents))
        self.assertIsNone(self.initial.calibration)

    def test_invalid_measurements_and_stale_hits_are_rejected(self):
        first, second = self.picks
        for reference in [None, False, "20", 0, -2, float("nan"), float("inf"), 0.00001, 2000]:
            with self.subTest(reference=reference), self.assertRaises(ReconstructionError):
                calibrate(self.mesh, self.picks, reference, original_faces=12)
        for picks in [[], [first], [first, first], [first, None], [first, {"face": -1}],
                      [first, dict(second, face=12)], [first, dict(second, point=[0, 0, 0])],
                      [first, dict(second, point=[0, float("nan"), 1])]]:
            with self.subTest(picks=picks), self.assertRaises(ReconstructionError):
                calibrate(self.mesh, picks, 30, original_faces=12)

    def test_repair_rechecks_physical_span_after_calibration(self):
        sphere = trimesh.creation.icosphere(subdivisions=2, radius=3)
        sphere.update_faces(np.arange(len(sphere.faces)) != 0)
        initial = export_mesh(sphere, self.root / "small", 6, 24, 0, repair_mm=2)
        mesh = trimesh.load_mesh(self.root / "small/model.stl")
        self.assertEqual(initial.holes_filled, 1)
        with self.assertRaisesRegex(ReconstructionError, "patches"):
            calibrate(mesh, [hit(mesh, 1), hit(mesh, len(mesh.faces) - 1)], 5,
                      original_faces=initial.before.triangles)
        points = [hit(mesh, 10), hit(mesh, 150)]
        distance = np.linalg.norm(np.subtract(*(p["point"] for p in points)))
        c = calibrate(mesh, points, 3 * distance, original_faces=initial.before.triangles)
        large = export_mesh(sphere, self.root / "large", 6, 24, 0, repair_mm=2, calibration=c)
        self.assertEqual(large.holes_filled, 0)
        self.assertEqual(large.boundaries[0].action, "over limit")
        self.assertAlmostEqual(max(large.dimensions_mm), 18)
        self.assertFalse(large.closed_volume)


if __name__ == "__main__":
    unittest.main()
