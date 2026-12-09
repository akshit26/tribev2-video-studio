"""Small, language-independent audio and sampled-frame observations.

These are production clues, not emotion recognition or an aesthetic score.
"""
from __future__ import annotations

import math
from pathlib import Path


class AudioEvidenceError(ValueError):
    """A safe, actionable extraction message suitable for the review UI."""


def extract_audio(video, destination):
    """Decode one mono PCM16 track; bounded FFmpeg, no model or GPU allocation."""
    import subprocess
    import imageio_ffmpeg
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-nostdin', '-y', '-v', 'error',
        '-i', str(video), '-map', '0:a:0', '-t', '901', '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', str(destination)],
        capture_output=True, timeout=180, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        if b'matches no streams' in result.stderr:
            raise AudioEvidenceError('No audio stream was found in this video. Speech and audio delivery are unavailable.')
        raise AudioEvidenceError('The audio track could not be decoded. Speech and audio delivery are unavailable.')
    return destination


def review_frame_times(video, duration):
    """Balance whole-clip coverage with shots that look different from earlier picks."""
    import subprocess
    import imageio_ffmpeg
    import numpy as np
    # Select on original timestamps. A regular fps filter can shift a cut into
    # the preceding sample, especially on variable-frame-rate phone footage.
    import re
    step = max(.5, duration / 360)
    scan = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-nostdin', '-loglevel', 'info',
        '-i', str(video), '-an', '-vf',
        f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{step})',scale=24:24,showinfo",
        '-fps_mode','vfr','-pix_fmt','rgb24','-f','rawvideo','pipe:1'],
        capture_output=True, check=True, timeout=120, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    times = [float(t) for t in re.findall(rb'\bpts_time:([0-9.eE+-]+)', scan.stderr)]
    pixels = np.frombuffer(scan.stdout,dtype=np.uint8).reshape(-1,24,24,3)
    if len(times) != len(pixels) or not times:
        raise ValueError('Could not match preview frames to media timestamps.')
    valid = [i for i,t in enumerate(times) if 0 <= t < duration]
    if not valid:
        raise ValueError('Preview frames are outside the media duration.')
    # Coverage anchors preserve the opening, middle and closing even when the
    # speaker stays on camera. Spend the remaining budget on visual variety.
    selected = {min(valid,key=lambda i:abs(times[i]-target))
                for target in np.linspace(times[valid[0]],times[valid[-1]],8)}
    pixels = pixels.astype(np.float32)
    distances = np.full(len(times),np.inf)
    def include(index):
        np.minimum(distances, np.abs(pixels-pixels[index]).mean(axis=(1,2,3)),out=distances)
    for index in selected:
        include(index)
    anchors = sorted(selected)
    for left,right in zip(anchors,anchors[1:]):
        candidates = [i for i in valid if left < i < right]
        if candidates:
            # Favor distinct moments within each interval so a busy closing
            # sequence cannot consume the entire demonstration's frame budget.
            def interval_priority(i):
                separation=min(times[i]-times[left],times[right]-times[i])
                return (distances[i]*min(1.,separation/max(step,duration/40)), separation)
            best=max(candidates,key=interval_priority)
            selected.add(best)
            include(best)
    while len(selected) < min(16,len(valid)):
        candidates = [i for i in valid if i not in selected]
        def priority(i):
            separation = min(abs(times[i]-times[j]) for j in selected)
            return (distances[i] * min(1.,separation / max(step, duration/40)), separation)
        best = max(candidates,key=priority)
        selected.add(best)
        include(best)
    return [times[i] for i in sorted(selected)]


def extract_visual_frames(video,output,duration):
    """Extract full-resolution evidence at the selected preview timestamps."""
    import subprocess
    import imageio_ffmpeg
    output=Path(output)/'frames'
    output.mkdir(parents=True,exist_ok=True)
    try:
        times=review_frame_times(video,duration)
    except (ValueError,subprocess.SubprocessError):
        times=[duration*.98*i/15 for i in range(16)]
    frames=[]
    for i,timestamp in enumerate(times):
        target=output/f'sample_{i}.jpg'
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-nostdin','-y','-v','error','-ss',str(timestamp),
            '-i',str(video),'-frames:v','1','-vf','scale=640:640:force_original_aspect_ratio=decrease',str(target)],
            capture_output=True,check=True,timeout=30,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if not target.is_file():raise ValueError('FFmpeg did not return the sampled frame.')
        frames.append({'timestamp':timestamp,'path':str(target)})
    return frames


async def extract_media_parallel(video,output,duration,language='auto',corrected=None):
    """Run visual FFmpeg and audio/Whisper concurrently without blocking ASGI."""
    import asyncio
    import time
    started=time.monotonic()
    frames,pacing=await asyncio.gather(asyncio.to_thread(extract_visual_frames,video,output,duration),
                                      asyncio.to_thread(analyze_audio_evidence,video,output,duration,language,corrected),return_exceptions=True)
    warnings=[]
    if isinstance(frames,Exception):
        warnings.append('Visual sampling unavailable: '+type(frames).__name__)
        frames=[]
    if isinstance(pacing,Exception):
        pacing=unavailable_pacing(pacing,duration)
    if not pacing.get('available'):
        warnings.append(pacing['note'])
    delivery=pacing.get('audio_observations',{})
    if not delivery.get('available'):
        warnings.append(delivery.get('note','Audio delivery measurements are unavailable.'))
    warnings.extend(pacing.get('warnings',[]))
    return {'frames':frames,'pacing':pacing,'warnings':list(dict.fromkeys(warnings)),
            'extraction_seconds':round(time.monotonic()-started,3)}


def unavailable_pacing(error, duration):
    note=str(error) if isinstance(error,AudioEvidenceError) else 'Audio transcription unavailable: '+type(error).__name__+'. Check the audio track or retry transcription.'
    return {'available':False,'duration_seconds':duration,'wpm':None,'words':[],
            'text':'','dead_air':[],'note':note}


def analyze_audio_evidence(video,output,duration,language='auto',corrected=None):
    """Keep decoded waveform evidence even when speech recognition fails.

    A corrected transcript supplies words; it never replaces measuring the
    uploaded audio track. These measurements do not imply that a vision model
    can hear an MP4 attachment.
    """
    try:
        pacing=(corrected_transcript_pacing(corrected,duration)
                if corrected and corrected.get('manually_corrected') is True
                else transcribe_pacing(video,output,language))
        if (pacing.get('available') and not pacing.get('manually_corrected')
                and type(pacing.get('duration_seconds')) in (int,float)
                and abs(pacing['duration_seconds']-duration)>.05):
            # A soundtrack may end before its video. WPM and trailing speech
            # gaps must cover the full video rather than only the WAV length.
            pacing=dict(pacing,**pacing_from_words(pacing.get('words',[]),duration))
    except Exception as exc:
        pacing=unavailable_pacing(exc,duration)
    try:
        delivery=voice_from_video(Path(video))
        if delivery.get('available'):
            delivery=dict(delivery,media_duration_seconds=duration)
    except Exception as exc:
        delivery={'available':False,'sources':[],
                  'note':str(exc) if isinstance(exc,AudioEvidenceError) else
                  'Decoded audio delivery measurements unavailable: '+type(exc).__name__+'.'}
    pacing=dict(pacing,audio_observations=delivery)
    pacing['evidence_scope']=('decoded_audio_and_transcript' if pacing.get('available') and delivery.get('available')
                             else 'decoded_audio_only' if delivery.get('available')
                             else 'corrected_transcript_without_audio' if pacing.get('manually_corrected')
                             else 'transcript_only' if pacing.get('available') else 'unavailable')
    return pacing


def pacing_from_words(words, duration):
    """Speech-free intervals, not acoustic silence: background music may remain."""
    if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
        raise ValueError('Audio duration must be positive.')
    if not isinstance(words,list):
        raise ValueError('Whisper word timestamps must be a list.')
    cleaned = []
    for word in words:
        if not isinstance(word,dict):
            raise ValueError('Invalid Whisper word timestamp.')
        start, end = word.get('start'), word.get('end')
        if (type(start) not in (int, float) or type(end) not in (int, float)
                or not math.isfinite(start) or not math.isfinite(end) or not 0 <= start <= end <= duration + .1):
            raise ValueError('Invalid Whisper word timestamp.')
        if isinstance(word.get('word'), str) and '\ufffd' in word['word']:
            raise AudioEvidenceError('Speech recognition returned damaged text; no transcript or WPM can be verified.')
        if isinstance(word.get('word'), str) and any(char.isalnum() for char in word['word']):
            cleaned.append(dict(start=start, end=min(end, duration), word=str(word['word']).strip()))
    cleaned.sort(key=lambda w: (w['start'], w['end']))
    gaps, cursor = [], 0.
    for word in cleaned:
        if word['start'] - cursor > 1.:
            gaps.append({'start': round(cursor, 3), 'end': round(word['start'], 3)})
        cursor = max(cursor, word['end'])
    if duration - cursor > 1.:
        gaps.append({'start': round(cursor, 3), 'end': round(duration, 3)})
    note='WPM uses full clip duration. Gaps are ASR speech-free intervals; music/noise may remain.'
    if not cleaned:note+=' No speech was recognized; this alone does not establish silence or absence of speech.'
    return {'available': True, 'duration_seconds': round(duration, 3), 'word_count': len(cleaned),
            'wpm': round(len(cleaned) * 60 / duration, 1), 'dead_air': gaps,
            'words': cleaned, 'text': ' '.join(w['word'] for w in cleaned),
            'note': note}


def transcribe_pacing(video, output, language='auto'):
    """Use Groq if explicitly configured; otherwise an already-cached local Whisper."""
    import json
    import subprocess
    import sys
    import wave
    from studio_script_nvidia import nvidia_token
    output = Path(output)
    wav = extract_audio(video, output / 'audit_audio.wav')
    with wave.open(str(wav), 'rb') as stream:
        duration = stream.getnframes() / stream.getframerate()
    if duration > 900:
        raise AudioEvidenceError('Audio analysis supports clips up to 15 minutes.')
    # Preserve supported language codes such as Tamil/Telugu instead of silently
    # reverting regional-language uploads to automatic detection.
    from studio_review import LANGUAGES
    if language not in LANGUAGES:
        language = {'English':'en','Hindi':'hi','Hinglish':'hi','Hindi (Roman)':'hi'}.get(language,'auto')
    token = nvidia_token('GROQ_API_KEY')
    warnings=[]
    if token:
        try:
            from openai import OpenAI
            with OpenAI(base_url='https://api.groq.com/openai/v1', api_key=token, timeout=90, max_retries=0) as client, wav.open('rb') as audio:
                response = client.audio.transcriptions.create(model='whisper-large-v3', file=audio,
                    response_format='verbose_json', timestamp_granularities=['word'],
                    **({'language': language} if language != 'auto' else {}))
            words = response.model_dump().get('words')
            if not isinstance(words, list):
                raise ValueError('Whisper returned no word timestamps.')
            model = 'groq/whisper-large-v3'
        except Exception:
            warnings.append('Hosted speech recognition was unavailable; a cached local Whisper model was used.')
            token=None
    if not token:
        root = Path(__file__).resolve().parent
        candidates = [root / 'cache' / ('faster-whisper-' + name) for name in ('small', 'tiny', 'medium')]
        local = next((p for p in candidates if (p / 'model.bin').is_file()), None)
        if local is None:
            raise AudioEvidenceError('Speech recognition unavailable. Configure GROQ_API_KEY or install a cached local Whisper model. Audio delivery can still be measured.')
        # A separate process gives local ASR a real cancellation/deadline boundary.
        target = output / 'audit_words.json'
        subprocess.run([sys.executable, str(Path(__file__).resolve()), '--audit-asr', str(wav),
                        str(local), str(target), language], check=True, capture_output=True,
                       timeout=180, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        words = json.loads(target.read_text(encoding='utf-8'))
        model = 'local/' + local.name
    result = pacing_from_words(words, duration)
    result.update(model=model, language=language)
    if warnings:result['warnings']=warnings
    return result


def corrected_transcript_pacing(transcript, duration):
    """Honor human corrections without inventing individual word timestamps."""
    segments=transcript.get('segments')
    if not isinstance(segments,list) or not segments:
        raise ValueError('Corrected transcript has no timestamped segments.')
    interval_words=[]
    for segment in segments:
        if not isinstance(segment,dict) or not isinstance(segment.get('text'),str) or not segment['text'].strip():
            raise ValueError('Corrected transcript has an invalid segment.')
        interval_words.append(dict(start=segment.get('start'),end=segment.get('end'),word=segment['text'].strip()))
    result=pacing_from_words(interval_words,duration)
    count=sum(len(segment['word'].split()) for segment in interval_words)
    result.update(word_count=count,wpm=round(count*60/duration,1),words=[],
        segments=[dict(start=w['start'],end=w['end'],text=w['word']) for w in interval_words],
        manually_corrected=True,language=transcript.get('language','auto'),model='human-corrected transcript',
        note='Manually corrected transcript. WPM uses full clip duration; speech-free gaps use original segment boundaries. Individual word timestamps are unavailable.')
    return result


def voice_observations(samples, sample_rate=16000, seconds_per_span=10):
    import numpy as np

    audio = np.asarray(samples, dtype=np.float32)
    if type(sample_rate) is not int or sample_rate <= 0 or type(seconds_per_span) is not int or seconds_per_span <= 0:
        raise ValueError('Audio sample rate and observation span must be positive integers.')
    if audio.ndim == 2:
        audio = audio.mean(axis=1)
    if not len(audio):
        return {"available": False, "sources": [], "note": "No decoded audio samples."}
    if audio.ndim != 1 or not np.all(np.isfinite(audio)):
        raise ValueError('Audio samples must be a finite mono waveform.')
    frame_size = max(256, round(sample_rate * .08))
    frame_count = len(audio) // frame_size
    if not frame_count:
        return {"available": False, "sources": [], "note": "Audio is too short for delivery measurements."}
    frames = audio[:frame_count * frame_size].reshape(frame_count, frame_size)
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    db = 20 * np.log10(np.maximum(rms, 1e-8))
    active_floor = max(-46., float(np.percentile(db, 80)) - 20.)
    active = db >= active_floor
    pitch = np.full(frame_count, np.nan)
    low_lag, high_lag = max(1, round(sample_rate / 350)), min(frame_size - 1, round(sample_rate / 75))
    for index in np.flatnonzero(active):
        frame = frames[index] - frames[index].mean()
        if float(np.sqrt(np.mean(frame * frame))) < .006:
            continue
        spectrum = np.fft.rfft(frame * np.hanning(frame_size), n=frame_size * 2)
        correlation = np.fft.irfft(spectrum * spectrum.conj())[:frame_size]
        if correlation[0] <= 1e-8:
            continue
        lag = low_lag + int(np.argmax(correlation[low_lag:high_lag + 1]))
        if correlation[lag] / correlation[0] >= .45:
            pitch[index] = sample_rate / lag
    duration = len(audio) / sample_rate
    sources = []
    for start in range(0, math.ceil(duration), seconds_per_span):
        end = min(duration, start + seconds_per_span)
        lo, hi = int(start / .08), min(frame_count, int(math.ceil(end / .08)))
        levels = db[lo:hi]
        voiced = pitch[lo:hi]
        voiced = voiced[np.isfinite(voiced)]
        active_levels = levels[levels >= active_floor]
        if not len(levels):
            continue
        dynamic = float(np.percentile(active_levels, 90) - np.percentile(active_levels, 10)) if len(active_levels) >= 4 else None
        pitch_span = float(12 * np.log2(np.percentile(voiced, 90) / np.percentile(voiced, 10))) if len(voiced) >= 8 else None
        # Very wide ranges from a short ad usually mix voice, music, and octave
        # tracking errors. Do not present those as expressive vocal delivery.
        if pitch_span is not None and pitch_span > 14:
            pitch_span = None
        quiet = float(np.mean(levels < active_floor))
        values = {"start": round(float(start), 2), "end": round(float(end), 2),
                  "quiet_fraction": round(quiet, 2),
                  "level_span_db": round(dynamic, 1) if dynamic is not None else None,
                  "pitch_span_semitones": round(pitch_span, 1) if pitch_span is not None else None,
                  "median_level_dbfs": round(float(np.median(active_levels)), 1) if len(active_levels) else None}
        pieces = [f"Audio {start:.0f}-{end:.0f}s: {round((1-quiet)*100)}% above the local quiet threshold"]
        if dynamic is not None:
            pieces.append(f"active-level span {dynamic:.1f} dB")
        if pitch_span is not None:
            pieces.append(f"estimated pitch span {pitch_span:.1f} semitones")
        pieces.append("music/noise may affect these measures")
        sources.append(dict(values, id=f"A{len(sources)+1}", kind="audio", text="; ".join(pieces)))
    return {"available": True, "sources": sources,
            "duration_seconds":round(duration,3),
            "peak_dbfs":round(float(20*np.log10(max(float(np.max(np.abs(audio))),1e-8))),1),
            "rms_dbfs":round(float(20*np.log10(max(float(np.sqrt(np.mean(audio*audio))),1e-8))),1),
            "clipped_fraction":round(float(np.mean(np.abs(audio)>=.999)),4),
            "note": "Measured loudness/pitch variation and quiet intervals are delivery proxies, not recognized emotion. Music, noise, and multiple speakers can distort them."}


def voice_from_video(video: Path):
    samples = decode_pcm(video)
    if not len(samples):
        return {"available": False, "sources": [], "note": "No decodable audio stream."}
    return voice_observations(samples)


def decode_pcm(video: Path, sample_rate=16000):
    """Decode the actual waveform; a long MoviePy to_soundarray call can repeat one sample."""
    import subprocess
    import numpy as np
    import imageio_ffmpeg

    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error", "-i", str(video),
               "-map", "0:a:0", "-t", "901", "-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "f32le", "pipe:1"]
    result = subprocess.run(command, capture_output=True, timeout=180,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if result.returncode:
        if b'matches no streams' in result.stderr:
            raise AudioEvidenceError('No audio stream was found in this video. Speech and audio delivery are unavailable.')
        raise AudioEvidenceError('The audio track could not be decoded. Audio delivery is unavailable.')
    return np.frombuffer(result.stdout, dtype="<f4")


def visual_observations(output: Path, scenes: list[dict], duration: float, limit=8):
    import cv2
    import numpy as np

    if not scenes:
        return {"available": False, "sources": [], "note": "No sampled frames."}
    chosen = [scenes[round(i * (len(scenes) - 1) / (min(limit, len(scenes)) - 1))]
              for i in range(min(limit, len(scenes)))] if len(scenes) > 1 else scenes
    sources = []
    for scene in chosen:
        path = output / scene["frame_file"]
        frame = cv2.imread(str(path))
        if frame is None:
            continue
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        brightness = float(gray.mean())
        contrast = float(gray.std())
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        caption = str(scene.get("caption", "")).strip()
        if caption in {"Selected source frame", "Sampled video frame"}:
            caption = "No frame description"
        text = (f"Frame at {scene['time_seconds']:.1f}s; automatic description (may be wrong): {caption}; "
                f"measured brightness {brightness:.0f}/255, contrast {contrast:.0f}, sharpness {sharpness:.0f}")
        sources.append({"id": f"V{len(sources)+1}", "kind": "visual", "start": float(scene["time_seconds"]),
                        "end": min(float(duration), float(scene["time_seconds"]) + 1),
                        "frame_file": scene["frame_file"], "text": text,
                        "brightness": round(brightness, 1), "contrast": round(contrast, 1),
                        "sharpness": round(sharpness, 1)})
    return {"available": bool(sources), "sources": sources,
            "note": "Frame descriptions are fallible; brightness, contrast and sharpness are measured only on sampled images. They do not prove aesthetic quality or reveal every shot."}


if __name__ == '__main__':
    import sys, json
    if len(sys.argv) != 6 or sys.argv[1] != '--audit-asr':
        raise SystemExit('This worker is invoked by the audio pacing pipeline.')
    from faster_whisper import WhisperModel
    model = WhisperModel(sys.argv[3], device='cpu', compute_type='int8', cpu_threads=4, local_files_only=True)
    segments, info = model.transcribe(sys.argv[2], word_timestamps=True, beam_size=1,
        language=None if sys.argv[5]=='auto' else sys.argv[5], vad_filter=True)
    words = [dict(start=w.start, end=w.end, word=w.word) for segment in segments for w in (segment.words or [])]
    Path(sys.argv[4]).write_text(json.dumps(words, ensure_ascii=False), encoding='utf-8')
