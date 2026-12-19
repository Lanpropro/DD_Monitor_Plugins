"""Offline Qwen3-ASR entry point with no Qt or host process dependencies."""
import json
from pathlib import Path
import sys


MODEL_FILES = {
    'conv_frontend': 'conv_frontend.onnx',
    'encoder': 'encoder.int8.onnx',
    'decoder': 'decoder.int8.onnx',
    'tokenizer': 'tokenizer',
}
REQUIRED = (MODEL_FILES['conv_frontend'], MODEL_FILES['encoder'], MODEL_FILES['decoder'],
            'silero_vad.onnx', 'tokenizer/vocab.json', 'tokenizer/merges.txt', 'tokenizer/tokenizer_config.json')
RATE = 16000


def transcribe(audio, model, *, language='', libraries=None, checkpoint=None, publish=None):
    # The live interpreter's graphical installer prepares wheels without a Python executable.
    if libraries:
        sys.path.append(str(libraries))
    try:
        import numpy as np
        import sherpa_onnx as sherpa
    except ImportError as error:
        raise RuntimeError('请选择装有 sherpa-onnx 和 NumPy 的 Python 运行环境，可使用实时翻译准备的环境。') from error
    finally:
        if libraries:
            sys.path.remove(str(libraries))
    factory = getattr(sherpa.OfflineRecognizer, 'from_qwen3_asr', None)
    if factory is None:
        raise RuntimeError('所选 Python 的 sherpa-onnx 版本不支持 Qwen3-ASR。')
    recognizer = factory(**{key: str(model / name) for key, name in MODEL_FILES.items()},
                         num_threads=2, provider='cpu', max_total_len=512, max_new_tokens=128)
    config = sherpa.VadModelConfig()
    config.silero_vad.model = str(model/'silero_vad.onnx')
    config.silero_vad.threshold = .5
    config.silero_vad.min_speech_duration = .15
    config.silero_vad.min_silence_duration = .35
    config.silero_vad.max_speech_duration = 8
    config.sample_rate = RATE
    config.num_threads = 1
    vad = sherpa.VoiceActivityDetector(config, buffer_size_in_seconds=15)
    window = config.silero_vad.window_size

    def segments(total):
        while not vad.empty():
            if checkpoint:
                checkpoint()
            segment = vad.front
            samples = np.asarray(segment.samples, dtype=np.float32).copy()
            start = segment.start / RATE
            end = min(total, start + len(samples)/RATE)
            vad.pop()
            if end <= start:
                continue
            stream = recognizer.create_stream()
            if language:
                stream.set_option('language', language)
            stream.accept_waveform(RATE, samples)
            recognizer.decode_stream(stream)
            text = ' '.join(stream.result.text.split())
            if text:
                cue = {'start': start, 'end': end, 'text': text}
                if publish:
                    publish(cue)
                yield cue

    cues = []
    # FFmpeg writes mono, little-endian signed 16-bit PCM at RATE.
    with audio.open('rb') as source:
        size = audio.stat().st_size
        if not size or size % 2:
            raise RuntimeError('识别音频的格式不正确。')
        total = size / (2 * RATE)
        while block := source.read(2 * window):
            if checkpoint:
                checkpoint()
            samples = np.frombuffer(block, dtype='<i2').astype(np.float32) / 32768
            if len(samples) < window:
                samples = np.pad(samples, (0, window-len(samples)))
            vad.accept_waveform(samples)
            cues.extend(segments(total))
        vad.flush()
        cues.extend(segments(total))
    return cues


if __name__ == '__main__':
    model, audio, output = (Path(arg) for arg in sys.argv[1:4])
    try:
        with output.with_suffix('.jsonl').open('w', encoding='utf-8') as partial:
            def publish(cue):
                partial.write(json.dumps(cue, ensure_ascii=False) + '\n')
                partial.flush()

            result = {'cues': transcribe(audio, model, libraries=sys.argv[4] if len(sys.argv) > 4 else None,
                                         language=sys.argv[5] if len(sys.argv) > 5 else '', publish=publish)}
    except Exception as error:
        result = {'error': str(error)}
    output.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
