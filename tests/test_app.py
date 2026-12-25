import os
import runpy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import gradio as gr
import trimesh
from gradio.state_holder import SessionState

from app import create_app
from reconstruction import Scan


class ExportCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_launch_cleans_its_own_cache_without_lifespan_shutdown(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            sibling = parent / "keep"
            sibling.touch()

            def launch(studio, **options):
                cache = Path(studio.GRADIO_CACHE)
                self.assertEqual(cache.parent, parent)
                self.assertNotEqual(cache, parent)
                (cache / "model.stl").touch()

            with (
                patch.dict(os.environ, GRADIO_TEMP_DIR=directory, GRADIO_ANALYTICS_ENABLED="False"),
                patch("sys.argv", ["app.py"]),
                patch.object(gr.Blocks, "launch", launch),
            ):
                runpy.run_path(str(Path(__file__).resolve().parents[1] / "app.py"), run_name="__main__")
            self.assertEqual(list(parent.iterdir()), [sibling])

    async def test_shutdown_removes_preview_and_downloads(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, GRADIO_TEMP_DIR=directory, GRADIO_ANALYTICS_ENABLED="False"),
        ):
            studio = create_app()
            cache = Path(directory)
            self.assertEqual(Path(studio.GRADIO_CACHE), cache)
            sample = next(fn for fn in studio.fns.values() if fn.api_name == "sample")
            scan = Scan(trimesh.creation.box(extents=[3, 2, 1]), 32, 0)

            # Run the real export and Gradio's shutdown handler without camera hardware.
            async with studio.app.router.lifespan_context(studio.app):
                with patch("app.scan_photos", return_value=scan):
                    state = SessionState(studio)
                    for size in (60, 90):
                        await studio.process_api(sample, inputs=[size, False, True, 2], state=state)
                apply = next(fn.fn for fn in studio.fns.values() if fn.fn.__name__ == "apply_calibration")
                current = next(iter(state.state_data.values()))
                event = SimpleNamespace(action="reset", revision="obsolete")
                with self.assertRaisesRegex(gr.Error, "preview changed"):
                    apply(current, 90, False, True, 2, event)
                event.revision = current.revision
                with self.assertRaisesRegex(gr.Error, "new alignment"):
                    apply(current, 90, True, True, 2, event)
                exports = [p for p in cache.rglob("*") if p.suffix in {".glb", ".stl", ".json"}]
                self.assertCountEqual(
                    [p.name for p in exports],
                    ["model.glb", "model.stl", "original.stl", "diagnostics.json"] * 2,
                )

            self.assertEqual([p.name for p in exports if p.exists()], [])
