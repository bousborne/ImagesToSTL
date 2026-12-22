import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import trimesh

from mesh_repair import inspect_boundaries
from reconstruction import ReconstructionError, export_mesh, reconstruct


def punctured_sphere(radius=3):
    mesh = trimesh.creation.icosphere(subdivisions=2, radius=radius)
    mesh.update_faces(np.arange(len(mesh.faces)) != 0)
    return mesh


class RepairTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def test_off_by_default_and_can_revert_on_same_scan(self):
        mesh = punctured_sphere()
        source = mesh.triangles.copy()
        off, on, revert = (self.root / name for name in ("off", "on", "revert"))
        first = export_mesh(mesh, off, 6, 24, 0)
        self.assertFalse(first.closed_volume)
        self.assertEqual(first.boundary_edges, 3)
        self.assertEqual(first.before.triangles, first.triangles)
        self.assertFalse((off / "original.stl").exists())
        fixed = export_mesh(mesh, on, 6, 24, 0, repair_mm=2)
        self.assertEqual(fixed.holes_filled, 1)
        self.assertTrue(fixed.closed_volume)
        self.assertEqual(fixed.boundary_edges, 0)
        self.assertEqual(fixed.nonmanifold_edges, 0)
        self.assertEqual(fixed.triangles, first.triangles + 1)
        self.assertEqual(fixed.before.dimensions_mm, fixed.dimensions_mm)
        self.assertEqual((off / "model.stl").read_bytes(), (on / "original.stl").read_bytes())
        original = trimesh.load_mesh(on / "original.stl")
        repaired = trimesh.load_mesh(on / "model.stl")
        self.assertTrue(repaired.is_volume)
        np.testing.assert_array_equal(repaired.triangles[:-1], original.triangles)
        preview = trimesh.load_scene(on / "model.glb").to_geometry()
        self.assertEqual(len(preview.faces), len(repaired.faces))
        orange = np.all(preview.visual.vertex_colors == [255, 137, 52, 255], axis=1)
        self.assertEqual(orange.sum(), 3)
        self.assertTrue(orange[preview.faces[-1]].all())
        diagnostics = json.loads((on / "diagnostics.json").read_text())
        self.assertEqual(diagnostics["before"]["boundary_edges"], 3)
        self.assertEqual(diagnostics["boundary_edges"], 0)
        self.assertEqual(diagnostics["boundaries"][0]["action"], "filled")
        export_mesh(mesh, revert, 6, 24, 0)
        self.assertEqual((off / "model.stl").read_bytes(), (revert / "model.stl").read_bytes())
        np.testing.assert_array_equal(mesh.triangles, source)

    def test_measurement_uses_final_millimetres(self):
        mesh = punctured_sphere()
        report = export_mesh(mesh, self.root, 60, 24, 0, repair_mm=2)
        self.assertGreater(report.boundaries[0].span_mm, 9)
        self.assertEqual(report.boundaries[0].action, "over limit")
        self.assertEqual(report.holes_filled, 0)
        self.assertFalse(report.closed_volume)
        self.assertEqual((self.root / "model.stl").read_bytes(), (self.root / "original.stl").read_bytes())

    def test_multi_edge_patch_keeps_each_existing_face(self):
        mesh = trimesh.creation.icosphere(subdivisions=2, radius=3)
        mesh.update_faces(~(mesh.faces == 0).any(axis=1))
        mesh.remove_unreferenced_vertices()
        patched, details = inspect_boundaries(mesh, 2)
        self.assertEqual(len(details), 1)
        self.assertEqual(details[0].edges, 5)
        self.assertTrue(patched.is_volume)
        self.assertEqual(len(patched.faces), len(mesh.faces) + 5)
        np.testing.assert_array_equal(mesh.triangles, patched.triangles[:len(mesh.faces)])

    def test_mixed_sizes_leave_large_boundary_in_place(self):
        small = punctured_sphere()
        large = punctured_sphere(radius=10)
        large.apply_translation((16, 0, 0))
        mesh = trimesh.util.concatenate((small, large))
        report = export_mesh(mesh, self.root, max(mesh.extents), 32, 1, repair_mm=2)
        self.assertEqual(report.holes_filled, 1)
        self.assertCountEqual([b.action for b in report.boundaries], ["over limit", "filled"])
        self.assertEqual((report.before.boundary_edges, report.boundary_edges), (6, 3))
        self.assertFalse(report.closed_volume)
        self.assertEqual(report.components, 2)

    def test_closed_mesh_is_byte_identical(self):
        report = export_mesh(trimesh.creation.box(), self.root, 8, 24, 0, repair_mm=2)
        self.assertEqual(report.boundaries, [])
        self.assertTrue(report.closed_volume)
        self.assertEqual((self.root / "model.stl").read_bytes(), (self.root / "original.stl").read_bytes())

    def test_intentional_through_hole_has_no_boundary(self):
        ring = trimesh.creation.annulus(r_min=0.5, r_max=5, height=3)
        report = export_mesh(ring, self.root, 10, 24, 0, repair_mm=2)
        self.assertTrue(report.closed_volume)
        self.assertEqual(report.boundaries, [])
        self.assertEqual(report.holes_filled, 0)
        self.assertEqual(trimesh.load_mesh(self.root / "model.stl").euler_number, 0)

    def test_branching_or_nonplanar_boundary_is_skipped(self):
        mesh = trimesh.creation.icosphere(subdivisions=2, radius=3)
        touching = np.flatnonzero((mesh.faces == 0).any(axis=1))
        mesh.update_faces(~np.isin(np.arange(len(mesh.faces)), touching[[0, 2]]))
        unchanged, details = inspect_boundaries(mesh, 5)
        self.assertIs(unchanged, mesh)
        self.assertEqual(details[0].action, "complex boundary")

        other = trimesh.creation.icosphere(subdivisions=2, radius=3)
        faces = (other.faces == 0).any(axis=1)
        neighbor = other.faces[faces][0, 1]
        other.update_faces(~faces)
        other.vertices[neighbor] *= 1.3
        unchanged, details = inspect_boundaries(other, 5)
        self.assertIs(unchanged, other)
        self.assertEqual(details[0].action, "not planar")

    def test_do_not_fill_across_another_part(self):
        sphere = trimesh.creation.icosphere(subdivisions=3, radius=20)
        top = sphere.vertices[:, 2].argmax()
        sphere.update_faces(~(sphere.faces == top).any(axis=1))
        sphere.remove_unreferenced_vertices()
        post = trimesh.creation.box(extents=(0.5, 0.5, 3))
        post.apply_translation((0.75, 0.2, 20.5))
        mesh = trimesh.util.concatenate((sphere, post))
        report = export_mesh(mesh, self.root, 42, 24, 0, repair_mm=10)
        self.assertEqual(report.boundaries[0].action, "obstructed")
        self.assertEqual(report.holes_filled, 0)
        self.assertFalse(report.closed_volume)

    def test_optional_alignment_corrects_tilt_before_scaling(self):
        mesh = trimesh.creation.box(extents=[1, 2, 3])
        mesh.apply_transform(trimesh.transformations.rotation_matrix(0.64, [1, 2, 3]))
        report = export_mesh(mesh, self.root, 90, 24, 0, align=True)
        np.testing.assert_allclose(report.dimensions_mm, [90, 60, 30], atol=1e-5)
        stl = trimesh.load_mesh(self.root / "model.stl")
        self.assertTrue(stl.is_volume)
        self.assertAlmostEqual(stl.bounds[0, 2], 0)

    def test_invalid_span_stops_before_capture(self):
        for value in [0, -1, 20.1, float("nan"), float("inf")]:
            with self.subTest(value=value), self.assertRaisesRegex(ReconstructionError, "Maximum hole span"):
                reconstruct([], self.root, 60, repair_mm=value)


if __name__ == "__main__":
    unittest.main()
