import tempfile
import unittest
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image

from reconstruction import ReconstructionError, export_mesh, reconstruct, stage_photos


class PhotoTests(unittest.TestCase):
    def test_staging_preserves_bytes_and_accepts_multiple_formats(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            incoming = []
            for index in range(8):
                photo = root / f"input-{index}.{'jpg' if index % 2 else 'png'}"
                Image.new("RGB", (512, 520), (index, 12, 90)).save(photo)
                incoming.append(photo)
            directory = root / "staged"
            directory.mkdir()
            stage_photos(incoming, directory)
            self.assertEqual([p.read_bytes() for p in sorted(directory.iterdir())],
                             [p.read_bytes() for p in incoming])

    def test_invalid_photo_stops_before_reconstruction(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bad = root / "fake.jpg"
            bad.write_text("not an image")
            with self.assertRaisesRegex(ReconstructionError, "Photo 1 is unreadable"):
                stage_photos([bad] * 8, root)
            with self.assertRaisesRegex(ReconstructionError, "Choose 8–80"):
                stage_photos([bad], root)
            with self.assertRaisesRegex(ReconstructionError, "Longest side"):
                reconstruct([], root, None)


class MeshTests(unittest.TestCase):
    def test_stl_is_scaled_and_placed_on_bed_and_glb_matches_geometry(self):
        mesh = trimesh.creation.box(extents=(1.0, 2.0, 3.0))
        mesh.apply_translation((4, 5, 6))
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            report = export_mesh(mesh, out, 90, 32, 0)
            exported = trimesh.load_mesh(out / "model.stl")
            preview = trimesh.load_scene(out / "model.glb")
            np.testing.assert_allclose(exported.extents, [30, 60, 90], atol=1e-5)
            np.testing.assert_allclose(exported.bounds[0], [-15, -30, 0], atol=1e-5)
            np.testing.assert_allclose(preview.extents, [30, 90, 60], atol=1e-5)
            self.assertTrue(report.closed_volume)
            self.assertTrue(exported.is_volume)
            self.assertEqual(report.components, 1)
            self.assertEqual(report.triangles, len(exported.faces))
            self.assertEqual(report.boundary_edges, 0)

    def test_open_surface_is_exported_with_a_warning(self):
        mesh = trimesh.creation.box()
        mesh.update_faces(np.arange(len(mesh.faces)) > 0)
        with tempfile.TemporaryDirectory() as temp:
            report = export_mesh(mesh, Path(temp), 60, 16, 0)
            self.assertFalse(report.closed_volume)
            self.assertEqual(report.boundary_edges, 3)


if __name__ == "__main__":
    unittest.main()
