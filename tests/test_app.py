import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import trimesh
from gradio.state_holder import SessionState

from app import create_app
from reconstruction import Scan


class ExportCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_shutdown_removes_preview_and_downloads(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, GRADIO_TEMP_DIR=directory, GRADIO_ANALYTICS_ENABLED="False"
        ):
            studio = create_app()
            cache = Path(directory)
            self.assertEqual(Path(studio.GRADIO_CACHE), cache)
            sample = next(fn for fn in studio.fns.values() if fn.api_name == "sample")
            scan = Scan(trimesh.creation.box(extents=[3, 2, 1]), 32, 0)

            # Run the real export and Gradio's shutdown handler without camera hardware.
            async with studio.app.router.lifespan_context(studio.app):
                with patch("app.scan_photos", return_value=scan):
                    await studio.process_api(sample, inputs=[60, False, True, 2], state=SessionState(studio))
                exports = [p for p in cache.rglob("*") if p.suffix in {".glb", ".stl", ".json"}]
                self.assertCountEqual([p.name for p in exports],
                                      ["model.glb", "model.stl", "original.stl", "diagnostics.json"])

            self.assertEqual([p.name for p in exports if p.exists()], [])
