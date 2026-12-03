"""Reproduce the IMX708 low frame rate cutoff on an initialized Rev. B camera.

Run with /usr/bin/python3 tools/test_low_framerate.py --camera 0.
Omit --fps to run the complete sweep. Each point opens a fresh capture session.
"""

import argparse
import math
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

SIZE = (4608, 2592)
BASELINE = 9.4
RATES = (BASELINE, 8.58, 8.56, 5.0)


def observe(camera, frames, fps, *, settle=1, seconds=4):
    """Switch rate live and count completed requests after control propagation."""
    period = round(1_000_000 / fps)
    camera.set_controls({"FrameDurationLimits": (period, period)})
    time.sleep(settle)
    start = time.monotonic()
    time.sleep(seconds)
    end = time.monotonic()
    samples = [md for arrived, md in frames.copy() if start <= arrived < end]
    durations = [md["FrameDuration"] for md in samples if "FrameDuration" in md]
    timestamps = [md["SensorTimestamp"] for md in samples if "SensorTimestamp" in md]
    actual_fps = "n/a"
    if len(timestamps) > 1 and timestamps[-1] > timestamps[0]:
        actual_fps = f"{(len(timestamps) - 1) * 1e9 / (timestamps[-1] - timestamps[0]):.3f}"
    duration = f"{statistics.median(durations):g}" if durations else "n/a"
    print(f"fps={fps:g} requested_us={period} frames={len(samples)} "
          f"window_s={end - start:.2f} median_frame_us={duration} "
          f"measured_fps={actual_fps}", flush=True)
    return len(samples)


def capture(camera_num, target, preview=False):
    from picamera2 import Picamera2

    info = Picamera2.global_camera_info()
    if camera_num >= len(info):
        raise RuntimeError(f"Camera {camera_num} unavailable. Detected cameras: {info}")
    print(f"Camera {camera_num}: {info[camera_num]}", flush=True)
    if "imx708" not in info[camera_num].get("Model", "").lower():
        raise RuntimeError("This test requires an IMX708.")

    period = round(1_000_000 / BASELINE)
    with Picamera2(camera_num) as camera:
        config = camera.create_video_configuration(
            main={"size": (800, 450) if preview else (640, 480), "format": "YUV420"},
            raw={"size": SIZE}, sensor={"output_size": SIZE, "bit_depth": 10},
            controls={"FrameDurationLimits": (period, period)}, buffer_count=4,
        )
        camera.configure(config)
        active = camera.camera_configuration()
        sensor = active["sensor"]
        print(f"Configured sensor={sensor} raw={active['raw']}", flush=True)
        if tuple(sensor["output_size"]) != SIZE or sensor["bit_depth"] != 10:
            raise RuntimeError("Camera selected a different sensor mode.")

        frames = []
        camera.post_callback = lambda req: frames.append((time.monotonic(), req.get_metadata()))
        if preview:
            from picamera2 import Preview

            desktop = os.getenv("WAYLAND_DISPLAY") or os.getenv("DISPLAY", "").startswith(":")
            backend = Preview.QTGL if desktop else Preview.DRM
            print(f"Opening local display with {backend.name} at 800x450.", flush=True)
            camera.start_preview(backend, width=800, height=450)
        camera.start()
        print("BASELINE", flush=True)
        if observe(camera, frames, BASELINE) < 2:
            raise RuntimeError("Baseline failed. Check camera bring-up before testing lower rates.")
        if target != BASELINE:
            print("TARGET", flush=True)
            if preview:
                if observe(camera, frames, target, settle=4, seconds=20) < 2:
                    raise RuntimeError("Too few preview frames to measure the requested rate.")
            else:
                observe(camera, frames, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--fps", type=float, help="Run a single rate after the 9.4 fps baseline")
    parser.add_argument("--preview", action="store_true", help="Show the single-rate test on the Pi display")
    args = parser.parse_args()
    if args.preview and args.fps is None:
        parser.error("--preview requires --fps")
    if args.camera < 0:
        parser.error("--camera must be non-negative")
    if args.fps is not None:
        if not math.isfinite(args.fps) or not 0 < args.fps <= 1_000_000:
            parser.error("--fps must be a positive rate with a frame period of at least 1 us")
        capture(args.camera, args.fps, args.preview)
        return 0

    failed = False
    for fps in RATES:
        print(f"\n=== Camera {args.camera}, {fps:g} fps ===", flush=True)
        command = [sys.executable, str(Path(__file__).resolve()),
                   "--camera", str(args.camera), "--fps", str(fps)]
        try:
            result = subprocess.run(command, timeout=30, check=False)
        except subprocess.TimeoutExpired:
            print("Capture process timed out. Check the last completed measurement.", flush=True)
            if fps == BASELINE:
                return 1
            failed = True
            continue
        if result.returncode != 0:
            if fps == BASELINE:
                return 1
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
