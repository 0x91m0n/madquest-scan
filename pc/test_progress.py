import unittest

from progress import JobProgress


class JobProgressTest(unittest.TestCase):
    def test_alignment_preserves_sample_size_and_distinguishes_a_global_pass(self):
        state = JobProgress("splat")
        for line in (
            "Совмещение · 180 из 673 стереопар",
            "COLMAP · feature_extractor",
            "I... feature_extraction.cc] Processed file [120/360]",
        ):
            state.observe(line)
        self.assertEqual((state.phase, state.current, state.total), ("images", 120, 360))
        for line in (
            "Совмещение · запрашиваю CUDA/cuDSS для уточнения камер",
            "COLMAP · mapper",
            "Registering image #220 (num_reg_frames=83)",
            "Retriangulation and Global bundle adjustment",
        ):
            state.observe(line)
        self.assertEqual(state.detail, "Пересчёт всей сцены")
        self.assertEqual(state.model_pairs, 83)
        self.assertEqual(state.total, 0)
        self.assertEqual(state.stereo, "180 из 673 стереопар")
        self.assertEqual(state.backend, "CUDA/cuDSS")

    def test_preview_steps_report_exports_without_finishing_the_training_stage(self):
        state = JobProgress("splat")
        state.observe("Совмещено 340/360 кадров")
        state.observe("Gaussian Splat · 3,000 шагов · первый экспорт на шаге 1,000")
        self.assertEqual((state.checkpoint, state.current, state.total), (0, 0, 3000))
        state.observe("Splat сохранён · 1000/3000")
        self.assertEqual((state.phase, state.current, state.total), ("splat", 1000, 3000))
        self.assertIn("2 000", state.metrics())
        state.observe("Splat сохранён · 3000/3000")
        self.assertEqual(state.metrics(), "Финальный файл сохранён")
        self.assertEqual(state.registered, "Совмещено 340/360 кадров")

    def test_cpu_retry_resets_camera_count_and_depth_progress_is_measured(self):
        state = JobProgress("mesh")
        for line in (
            "Совмещение · запрашиваю CUDA/cuDSS для уточнения камер",
            "COLMAP · mapper",
            "Registering image #220 (num_reg_frames=83)",
            "Совмещение · CUDA/cuDSS прервалось. Повторяю уточнение на CPU.",
            "COLMAP · mapper",
        ):
            state.observe(line)
        self.assertEqual(state.backend, "CPU после сбоя CUDA")
        self.assertEqual(state.model_pairs, 0)
        state.observe("COLMAP · patch_match_stereo")
        state.observe("Processing view 7 / 30")
        self.assertEqual((state.phase, state.current, state.total), ("depth", 7, 30))


if __name__ == "__main__":
    unittest.main()
