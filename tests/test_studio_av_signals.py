import math
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from studio_av_signals import (AudioEvidenceError, analyze_audio_evidence,
                              decode_pcm, extract_audio, transcribe_pacing, voice_observations)


class AudioEvidenceTests(unittest.TestCase):
    def test_damaged_asr_is_not_scored(self):
        from studio_av_signals import pacing_from_words
        with self.assertRaisesRegex(AudioEvidenceError, 'damaged text'):
            pacing_from_words([{'start': 0, 'end': .3, 'word': 'word\ufffd'}], 5)

    def test_punctuation_alone_is_not_recognized_speech(self):
        from studio_av_signals import pacing_from_words
        pacing = pacing_from_words([{'start': 0, 'end': .3, 'word': '.'}], 5)
        self.assertEqual(pacing['word_count'], 0)
        self.assertEqual(pacing['wpm'], 0)
        self.assertEqual(pacing['text'], '')

    def test_ffmpeg_decodes_varying_waveform_and_voice_spans(self):
        # Regression: MoviePy previously supplied a repeated constant sample
        # for a real video, making vocal delivery measurements meaningless.
        rate = 16000
        seconds = 2
        t = np.arange(rate * seconds) / rate
        signal = .2 * np.sin(2 * math.pi * 180 * t)
        signal[rate:] *= .2
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "voice.wav"
            with wave.open(str(path), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(rate)
                out.writeframes((signal * 32767).astype("<i2").tobytes())
            decoded = decode_pcm(path)
        self.assertGreater(float(decoded.std()), .02)
        self.assertGreater(float(decoded[:rate].std()), float(decoded[rate:].std()) * 4)
        evidence = voice_observations(decoded, seconds_per_span=1)
        self.assertEqual([row["id"] for row in evidence["sources"]], ["A1", "A2"])
        self.assertNotEqual(evidence["sources"][0]["median_level_dbfs"],
                            evidence["sources"][1]["median_level_dbfs"])
        self.assertGreater(evidence['peak_dbfs'],-20)
        self.assertEqual(evidence['clipped_fraction'],0)

    def test_transcription_failure_retains_actual_audio_delivery(self):
        delivery={'available':True,'sources':[{'id':'A1','kind':'audio','text':'Decoded level measurement'}]}
        with patch('studio_av_signals.transcribe_pacing',side_effect=TimeoutError()),patch('studio_av_signals.voice_from_video',return_value=delivery):
            result=analyze_audio_evidence('clip.mp4','output',5)
        self.assertFalse(result['available'])
        self.assertIsNone(result['wpm'])
        self.assertEqual(result['evidence_scope'],'decoded_audio_only')
        self.assertEqual(result['audio_observations'],dict(delivery,media_duration_seconds=5))

    def test_correcting_words_still_measures_uploaded_audio(self):
        corrected=dict(manually_corrected=True,segments=[dict(start=0,end=2,text='Corrected words')])
        with patch('studio_av_signals.transcribe_pacing') as asr,patch('studio_av_signals.voice_from_video',side_effect=AudioEvidenceError('No audio stream was found.')) as waveform:
            result=analyze_audio_evidence('silent.mp4','output',3,corrected=corrected)
        asr.assert_not_called();waveform.assert_called_once()
        self.assertEqual(result['text'],'Corrected words')
        self.assertEqual(result['evidence_scope'],'corrected_transcript_without_audio')
        self.assertFalse(result['audio_observations']['available'])

    def test_short_soundtrack_uses_full_video_duration_for_wpm_and_gaps(self):
        speech=dict(available=True,duration_seconds=2,text='Two words',
                    words=[dict(start=0,end=.5,word='Two'),dict(start=.6,end=1.5,word='words')],wpm=60)
        with patch('studio_av_signals.transcribe_pacing',return_value=speech),patch('studio_av_signals.voice_from_video',return_value={'available':True,'sources':[]}):
            result=analyze_audio_evidence('clip.mp4','output',5)
        self.assertEqual(result['duration_seconds'],5)
        self.assertEqual(result['wpm'],24)
        self.assertEqual(result['dead_air'],[dict(start=1.5,end=5)])

    def test_hosted_failure_uses_local_whisper_and_keeps_tamil_language(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            wav=Path(folder)/'audio.wav'
            with wave.open(str(wav),'wb') as stream:
                stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(16000)
                stream.writeframes(bytes(32000))
            def local_worker(command,**kwargs):
                self.assertEqual(command[-1],'ta')
                Path(command[-2]).write_text(json.dumps([dict(start=0,end=.5,word='Test')]),encoding='utf-8')
            with patch('studio_av_signals.extract_audio',return_value=wav),patch('studio_script_nvidia.nvidia_token',return_value='test-key'),patch('openai.OpenAI',side_effect=RuntimeError('private provider message')),patch('pathlib.Path.is_file',return_value=True),patch('subprocess.run',side_effect=local_worker):
                result=transcribe_pacing('clip.mp4',folder,'ta')
        self.assertEqual(result['language'],'ta')
        self.assertTrue(result['model'].startswith('local/'))
        self.assertIn('cached local Whisper',result['warnings'][0])
        self.assertNotIn('private',str(result))

    def test_real_video_without_audio_is_reported_as_missing(self):
        import subprocess
        import imageio_ffmpeg
        with tempfile.TemporaryDirectory() as folder:
            video=Path(folder)/'silent.mp4'
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-nostdin','-y','-v','error',
                '-f','lavfi','-i','color=c=blue:s=32x32:d=0.5','-an',str(video)],check=True,capture_output=True,timeout=20)
            for decoder in (lambda:extract_audio(video,Path(folder)/'audio.wav'),lambda:decode_pcm(video)):
                with self.assertRaisesRegex(AudioEvidenceError,'No audio stream'):
                    decoder()
