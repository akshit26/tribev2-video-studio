"""Media inspection and environment setup for the optional local GPU workers."""
import csv
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent


def configure_environment():
    # Only load this project's token; never print it or pass it on a command line.
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and key.strip() == "HF_TOKEN" and value.strip():
                os.environ.setdefault("HF_TOKEN", value.strip().strip("\"'"))
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]


def inspect_video(video: Path, output: Path) -> dict:
    import cv2
    import numpy as np
    from moviepy import VideoFileClip
    from PIL import Image

    output.mkdir(parents=True, exist_ok=True)
    frames_dir = output / "frames"
    frames_dir.mkdir(exist_ok=True)
    rows = []
    with VideoFileClip(str(video)) as clip:
        info = {
            "video": str(video), "duration_seconds": clip.duration,
            "width": clip.w, "height": clip.h, "fps": clip.fps,
            "file_bytes": video.stat().st_size, "has_audio": clip.audio is not None,
        }
        capture = cv2.VideoCapture(str(video))
        metric_times = list(np.arange(0, clip.duration, 1.0))
        thumb_times = list(np.linspace(0, max(0, clip.duration - .1), 12))
        targets = sorted([('metric',i,float(t)) for i,t in enumerate(metric_times)] +
                         [('thumb',i,float(t)) for i,t in enumerate(thumb_times)], key=lambda x:x[2])
        sampled = {}
        target_index = frame_index = 0
        last_frame = None
        while target_index < len(targets):
            ok, frame = capture.read()
            if not ok: break
            last_frame = frame
            frame_time = frame_index / max(clip.fps, 1)
            while target_index < len(targets) and targets[target_index][2] <= frame_time + .5 / max(clip.fps,1):
                kind, index, second = targets[target_index]
                sampled[(kind,index)] = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                target_index += 1
            frame_index += 1
        capture.release()
        if last_frame is None:
            raise ValueError("Could not decode any video frames")
        # Phone containers can report a duration a few frames beyond the
        # decodable stream. Preserve requested trailing samples with the final
        # valid frame instead of failing the entire analysis.
        while target_index < len(targets):
            kind, index, second = targets[target_index]
            sampled[(kind,index)] = Image.fromarray(cv2.cvtColor(last_frame, cv2.COLOR_BGR2RGB))
            target_index += 1
        previous = None
        for i, second in enumerate(metric_times):
            frame = sampled[('metric',i)]
            gray = np.asarray(frame.resize((96, 96)).convert("L"), dtype=float)
            row = {"time_seconds": float(second), "brightness_0_255": float(gray.mean()),
                   "frame_difference_0_255": float(np.abs(gray - previous).mean()) if previous is not None else 0.0}
            previous = gray
            rows.append(row)
        for i, second in enumerate(thumb_times):
            frame = sampled[('thumb',i)]
            frame.thumbnail((288, 288))
            filename = f"frames/frame_{i:02d}.jpg"
            frame.save(output / filename)
        if clip.audio is not None:
            from studio_av_signals import decode_pcm, voice_observations
            audio_samples = decode_pcm(video)
            if not len(audio_samples):
                raise ValueError("The video reports audio but FFmpeg could not decode any samples")
            (output / "voice_signals.json").write_text(
                json.dumps(voice_observations(audio_samples), ensure_ascii=False, indent=2), encoding="utf-8")
            for row in rows:
                second = row["time_seconds"]
                end = min(second + 1, clip.duration)
                samples = audio_samples[int(second * 16000):int(end * 16000)]
                if not len(samples):
                    samples = audio_samples[-1:]
                row["audio_rms_dbfs"] = float(20 * np.log10(max(float(np.sqrt(np.mean(samples ** 2))), 1e-10)))
                row["audio_peak_dbfs"] = float(20 * np.log10(max(float(np.abs(samples).max()), 1e-10)))
    info["largest_sampled_visual_changes_seconds"] = [r["time_seconds"] for r in sorted(rows[1:], key=lambda r: r["frame_difference_0_255"], reverse=True)[:5]]
    (output / "video_info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    with (output / "video_metrics.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return info
