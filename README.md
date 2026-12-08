# MadQuest Scan

MadQuest Scan captures room and object scans on a Meta Quest 3 or 3S and reconstructs them locally on Windows. The headset records calibrated stereo JPEG pairs and available headset poses. The desktop app uses COLMAP to align photos and builds either a Gaussian Splat for Brush or a textured mesh for Blender.

[Инструкция на русском](README.ru.md)

## What you need

- A Quest 3 or 3S with an up-to-date Horizon OS, developer mode enabled, and a USB data cable for sideloading and importing scans.
- JDK 21, the Android SDK Platform 35, and Android SDK Platform-Tools for the Quest build.
- Windows x64, Python 3.13, and [uv](https://docs.astral.sh/uv/getting-started/installation/) for the desktop build. The dense mesh pipeline uses the CUDA build of COLMAP. Install Blender if you also want a `.blend` project.

The Quest app uses [Meta's Passthrough Camera API](https://developers.meta.com/vr/documentation/native/android/pca-native-overview/) through Camera2 and Meta Spatial SDK 0.15.0. Grant camera access when you start your first scan.

## Build and install on Quest

Run these commands from the repository root in PowerShell. Set `JAVA_HOME` to JDK 21 and `ANDROID_HOME` to your Android SDK.

```powershell
.\gradlew.bat :quest:assembleDebug :quest:testDebugUnitTest
& (Join-Path $env:ANDROID_HOME 'platform-tools\adb.exe') -d install -r quest\build\outputs\apk\debug\quest-debug.apk
```

Authorize USB debugging in the headset if prompted. Open **MadQuest Scan** from **Unknown Sources**. The app interface is in Russian.

## Capture and preview

1. Pick **Комната** for a room or **Объект** for an object. For an object, adjust the marker distance and crop zone so the target fits, then aim at its center.
2. Select **Начать съёмку** to start a room scan or **Зафиксировать и начать** to start an object scan. Move slowly and use the coverage hints to capture missing views.
3. Keep your hands and controllers below the cameras' view. The camera images contain whatever was physically in front of the headset. Hold either controller's stick to the left or right to slide the controls to the corresponding edge of your view. Release the stick to return the panel to the center.
4. Select **Сохранить сейчас** or press **B / Y** to finish. You can also pause and continue the same scan.
5. On Windows, select the scan and press **Забрать с Quest**. If the scan was saved to an external drive, use **Открыть папку скана…** and select the session folder containing `scan.json`.
6. Choose **Gaussian Splat** and **Быстрый просмотр**, then click **Собрать Splat**. The progress panel shows the current stage and counts reported by COLMAP or saved by Brush. Once step 1,000 is saved, **Открыть Splat** opens that snapshot in Brush while reconstruction continues. Open the latest export again to see the updated result. For a Blender mesh, choose **Текстурированная сетка**.

Quick preview aligns up to 180 stereo pairs spread evenly through the capture. **Баланс** and **Детальный** align all saved pairs.

Capture and reconstruction run locally. A scan folder may contain private photos and camera poses. Keep your own data under `scans/` or outside the repository. You can choose a writable USB drive as the capture folder on Quest or as the storage folder on Windows.

## Windows build

Install the local reconstruction tools below. Run the build from the repository root.

```powershell
.\pc\build-desktop.ps1 -Release 0.7
& '.\dist\0.7\MadQuest Scan\MadQuest Scan.exe'
```

Run the desktop UI directly from source with uv.

```powershell
uv run --python 3.13 --with-requirements pc/requirements-desktop.txt python pc/desktop.py
```

### Local reconstruction tools

- Unzip `colmap-x64-windows-cuda.zip` and place the release at `.tools/colmap-4.2.1/` so `bin/colmap.exe` and its DLLs stay together. [COLMAP 4.2.1 release](https://github.com/colmap/colmap/releases/tag/4.2.1)
- For GPU bundle adjustment, also unzip `COLMAP-4.2.1-windows-2022-CUDA-cuDSS-Caspar.zip` at `.tools/colmap-4.2.1-cudss/`. MadQuest Scan uses the CUDA-enabled Ceres solver in that build for camera alignment. It retries the mapper on CPU using the existing feature matches if the accelerated run fails. [Community COLMAP 4.2.1 build](https://github.com/lyehe/build_gpu_colmap/releases/tag/v4.2.1)
- Unzip `brush-app-x86_64-pc-windows-msvc.zip` and place `brush_app.exe` at `.tools/brush-0.3.0/brush_app.exe`. [Brush 0.3.0 release](https://github.com/ArthurBrussee/brush/releases/tag/v0.3.0)
- Enable access to ADB by setting `ANDROID_HOME` or putting the Android SDK's `platform-tools` directory on `PATH`. COLMAP, Brush, and Blender can also be found on `PATH`.

The first command validates an imported scan. Install the Python dependencies before running reconstruction and mesh export.

```powershell
python pc/scan.py check scans/SCAN_ID
python -m pip install -r pc/requirements.txt
python pc/scan.py reconstruct scans/SCAN_ID --output scans/SCAN_ID-model
```

The textured export is `room.glb` or `object.glb`. The latter is cropped around the target zone. The desktop app caches the preview alignment separately from the full alignment shared by the Balance and Detailed profiles. Reconstruction quality depends on lighting, texture, and overlap between views.

## Repository

- `quest/` contains the Kotlin capture app and JVM tests.
- `pc/` contains the Python desktop UI, CLI, and reconstruction scripts.
- `scans/`, `.tools/`, and `dist/` hold local captures, downloaded tools, and builds.

## License

The MadQuest Scan source code is licensed under the [GNU General Public License, version 3](LICENSE). Third-party dependencies retain their own licenses.
