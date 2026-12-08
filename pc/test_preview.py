import contextlib
from io import StringIO
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import desktop_worker
from profiles import PROFILES
import scan


class PreviewAlignmentTest(unittest.TestCase):
    def test_preview_samples_the_whole_scan_in_order(self):
        indexes = list(range(673))
        sample = scan.select_alignment_pairs(indexes, PROFILES["preview"].alignment_pair_limit)
        self.assertEqual(len(sample), 180)
        self.assertEqual((sample[0], sample[-1]), (0, 672))
        self.assertEqual(sample, sorted(set(sample)))
        self.assertLessEqual(max(right - left for left, right in zip(sample, sample[1:])), 4)
        self.assertEqual(scan.select_alignment_pairs(indexes[:24], 180), indexes[:24])
        self.assertEqual(scan.select_alignment_pairs(indexes, PROFILES["balanced"].alignment_pair_limit), indexes)

    def test_reconstruct_stages_whole_stereo_pairs_and_reports_input_and_sample_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "scan"
            source.mkdir()
            scan.write_json(source / "scan.json", {"id": "test", "version": 1, "position_unit": "m"})
            for index in range(1, 13):
                pair = source / "pairs" / f"{index:06d}"
                pair.mkdir(parents=True)
                for eye in scan.EYES:
                    (pair / f"{eye}.jpg").write_bytes(b"\xff\xd8\xff\xd9")
                scan.write_json(pair / "pair.json", {"skew_ns": 0, "left": {}, "right": {}})
            scan.write_json(source / "complete.json", {"pairs": 12})
            project = root / "project"
            with (patch.object(scan, "rig_config", return_value=[]),
                  patch.object(scan, "run_colmap") as run,
                  patch.object(scan, "select_model", return_value=(project / "sparse" / "0", 12)),
                  contextlib.redirect_stdout(StringIO())):
                scan.reconstruct(source, project, Path("colmap"), True, False, 1728,
                                 pair_limit=6, max_features=4096)

            expected = ["000001", "000003", "000005", "000008", "000010", "000012"]
            for eye in scan.EYES:
                self.assertEqual(sorted(image.stem for image in (project / "images" / eye).iterdir()), expected)
            self.assertEqual(run.call_args_list[0].kwargs["SiftExtraction.max_num_features"], 4096)
            report = scan.load_json(project / "report.json")
            self.assertEqual((report["pairs"], report["used_pairs"], report["registered_images"]), (12, 6, 12))

    def test_desktop_passes_preview_and_full_profile_settings_to_alignment(self):
        for profile in PROFILES:
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                project = root / "project"
                with (patch.object(scan, "colmap_path", return_value=Path("colmap")),
                      patch.object(scan, "cudss_mapper_path", return_value=Path("colmap-cudss")),
                      patch.object(scan, "reconstruct") as reconstruct,
                      patch.object(scan, "load_json", side_effect=[{"session": "scan"}, {"id": "scan"}]),
                      patch.object(desktop_worker, "brush_path", return_value=Path("brush")),
                      patch.object(scan, "train_splat")):
                    desktop_worker.process_scan(root / "scan", project, "splat", profile, project / "result")
                self.assertEqual(reconstruct.call_args.kwargs, {
                    "pair_limit": 180 if profile == "preview" else None,
                    "max_features": 4096 if profile == "preview" else 8192,
                    "gpu_mapper": Path("colmap-cudss"),
                })


class GpuMapperTest(unittest.TestCase):
    def test_accelerated_mapper_enables_gpu_bundle_adjustment(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            gpu_output = output / "sparse-gpu"
            model = gpu_output / "0"
            with (patch.object(scan, "run_colmap") as run,
                  patch.object(scan, "select_model", return_value=(model, 60)) as select,
                  contextlib.redirect_stdout(StringIO())):
                self.assertEqual(scan.map_cameras(Path("cpu"), Path("gpu"), Path("database.db"),
                                                  Path("images"), output), (model, 60))
            self.assertEqual(run.call_args.args, (Path("gpu"), "mapper"))
            self.assertEqual(run.call_args.kwargs["Mapper.ba_use_gpu"], 1)
            select.assert_called_once_with(Path("cpu"), gpu_output)

    def test_gpu_failure_reuses_database_and_retries_only_the_mapper(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            model = output / "sparse" / "0"
            database = output / "database.db"
            failure = subprocess.CalledProcessError(1, ["gpu", "mapper"])
            with (patch.object(scan, "run_colmap", side_effect=[failure, None]) as run,
                  patch.object(scan, "select_model", return_value=(model, 60)),
                  contextlib.redirect_stdout(StringIO())):
                result = scan.map_cameras(Path("cpu"), Path("gpu"), database, Path("images"), output)
            self.assertEqual(result, (model, 60))
            gpu, cpu = run.call_args_list
            self.assertEqual(cpu.args, (Path("cpu"), "mapper"))
            self.assertEqual(gpu.kwargs["database_path"], cpu.kwargs["database_path"])
            self.assertNotEqual(gpu.kwargs["output_path"], cpu.kwargs["output_path"])
            self.assertNotIn("Mapper.ba_use_gpu", cpu.kwargs)


if __name__ == "__main__":
    unittest.main()
