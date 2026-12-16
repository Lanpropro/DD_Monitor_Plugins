"""Offline protocol, local HTTP, Qt ownership and process lifecycle regression."""
import argparse
from concurrent.futures import Future
import hashlib
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import io
import json
import os
import shutil
import subprocess
from pathlib import Path
import sys
import tarfile
import tempfile
import threading
import time
import wave
import weakref
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
args, remaining = parser.parse_known_args()
sys.path.insert(0, str(args.host.resolve()))
os.environ['DDM_NO_SAVE'] = '1'
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QByteArray, QEvent, QProcess, QTimer, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QWidget
from ddm.plugins import StreamSource

spec = importlib.util.spec_from_file_location('check_translate_plugin', ROOT / 'plugins/live_translate/plugin.py')
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
from check_translate_plugin.options import (Options, QWEN_FILES, TOKENIZER_FILES, audio_arguments,
                                            with_bundled_defaults)
from check_translate_plugin.protocol import AudioGate, HEADER, MAX_FRAME, MAX_PENDING, read_frame
from check_translate_plugin.session import Session
from check_translate_plugin.translation import TranslationSlot, translate
from check_translate_plugin.local_translation import LocalTranslation, server_arguments
from check_translate_plugin.live_translation import LiveTranslation
from check_translate_plugin.audio_diagnostics import AudioDiagnostics, failure_message
from check_translate_plugin.embedded_recognition import EmbeddedRecognition
from check_translate_plugin.host_process import HostProcess
from check_translate_plugin.secret_store import available as secret_available, protect

APP = QApplication.instance() or QApplication([])


class LiveQueueTests(unittest.TestCase):
    def setUp(self):
        self.slot = LiveTranslation('')
        self.addCleanup(self.slot.close)
        self.requests = []
        self.skipped = []
        def submit(run, operation):
            future = Future()
            self.requests.append((operation, future))
            return future
        self.slot.pool.submit = submit
        self.options = Options(endpoint='http://localhost/v1', timeout=5)

    def enqueue(self, segment):
        event = self.slot.enqueue(dict(text=str(segment), segment_id=segment, revision=2, asr_ms=5),
                                  self.options, lambda: True)
        if event:
            self.skipped.append(event)
        return self.slot.poll()

    def test_bounded_backlog_and_context_then_music_or_source_reset(self):
        for segment in range(1, 6):
            self.assertIsNone(self.enqueue(segment))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual([event['segment_id'] for event in self.skipped], [2, 3])
        self.assertTrue(all(event['reason'] == 'backlog' and 'text' not in event for event in self.skipped))
        first, future = self.requests[0]
        future.set_result(('一', '', {}, .1))
        self.assertEqual(self.slot.poll()['segment_id'], 1)
        fourth, future = self.requests[1]
        self.assertEqual(fourth.args[0], '4')
        self.assertEqual(fourth.keywords['context'], ('2', '3'))
        self.slot.reset()
        self.assertFalse(fourth.keywords['current']())
        self.enqueue(6)
        self.assertEqual(len(self.requests), 2)
        future.set_result(('旧源', '', {}, .1))
        self.assertIsNone(self.slot.poll())
        sixth, _ = self.requests[2]
        self.assertEqual((sixth.args[0], sixth.keywords['context']), ('6', ()))

    def test_translation_previews_and_final_keep_utterance_media_time(self):
        caption = dict(text='文', segment_id=9, revision=2, asr_ms=5, speech_pts=12.375, caption_generation=3)
        self.slot.enqueue(caption, self.options, lambda: True)
        operation, future = self.requests[0]
        operation.keywords['on_partial']('增量')
        preview = self.slot.poll()
        self.assertEqual((preview['event'], preview['speech_pts']), ('translation_partial', 12.375))
        future.set_result(('完整译文', '', {}, .1))
        final = self.slot.poll()
        self.assertEqual((final['event'], final['speech_pts']), ('translation', 12.375))
        self.assertEqual((preview['caption_generation'], final['caption_generation']), (3, 3))

    def test_timed_out_operation_does_not_queue_another_network_call(self):
        with patch('check_translate_plugin.live_translation.monotonic', return_value=0):
            self.enqueue(1)
            self.enqueue(2)
            preview = self.requests[0][0].keywords['on_partial']
            preview('中间')
            self.assertEqual(self.slot.poll()['translated'], '中间')
        with patch('check_translate_plugin.live_translation.monotonic', return_value=6):
            update = self.slot.poll()
            self.assertEqual(update['translated'], '')
            self.assertIn('超过', update['warning'])
            preview('已经失效')
            self.assertIsNone(self.slot.poll())
            self.assertEqual(len(self.requests), 1)
            self.requests[0][1].set_result(('过期译文', '', {}, 6))
            self.assertIsNone(self.slot.poll())
            self.assertEqual(self.requests[1][0].args[0], '2')

    def test_delayed_local_budget_uses_actual_remaining_lead_when_dequeued(self):
        options = replace(self.options, playback_delay=8, timeout=1.5)
        position = [10.]
        self.slot._playback_position = lambda: (position[0], 'playback')
        def enqueue(segment, pts):
            row = dict(text=str(segment), segment_id=segment, revision=1, speech_pts=pts, asr_ms=0)
            self.slot.enqueue(row, options, lambda: True)
        with patch('check_translate_plugin.live_translation.monotonic', return_value=100):
            enqueue(1, 30)  # Startup lead can exceed the requested delay.
            enqueue(2, 18)
            enqueue(3, 19)
            request, future = self.requests[0]
            self.assertEqual((request.args[1].timeout, request.keywords['request_deadline']), (8, 108))
        position[0] = 14
        with patch('check_translate_plugin.live_translation.monotonic', return_value=104):
            future.set_result(('一', '', {}, 4))
            self.assertEqual(self.slot.poll()['translation_budget_ms'], 8000)
            # One more sentence is queued behind the second. Preserve its ordinary budget.
            request, future = self.requests[1]
            self.assertEqual(request.args[1].timeout, 1.5)
        position[0] = 16
        with patch('check_translate_plugin.live_translation.monotonic', return_value=106):
            future.set_result(('', '', {}, 1.6))
            finished = self.slot.poll()
            self.assertEqual((finished['translation_budget_source'], finished['translation_timed_out']),
                             ('backlog', True))
            request, future = self.requests[2]
            self.assertEqual((request.args[1].timeout, request.keywords['request_deadline']), (3, 109))
            future.set_result(('三', '', {}, 1.9))
            finished = self.slot.poll()
            self.assertEqual((finished['translation_queue_ms'], finished['translation_budget_source'],
                              finished['translation_timed_out']), (6000, 'playback', False))

    def test_extended_budget_is_limited_to_delayed_local_mode_and_never_shortens_configured_wait(self):
        self.slot._playback_position = lambda: (3., 'pcm')
        row = dict(speech_pts=8.)
        configured = replace(self.options, timeout=1.5)
        self.assertEqual(self.slot._budget(row, configured), (1.5, 'configured'))
        api = replace(configured, playback_delay=6, translation_mode='api')
        self.assertEqual(self.slot._budget(row, api), (1.5, 'configured'))
        local = replace(configured, playback_delay=6)
        self.assertEqual(self.slot._budget(row, local), (5., 'pcm'))
        self.assertEqual(self.slot._budget(dict(speech_pts=2.), local), (1.5, 'pcm'))

    def test_coalesces_preview_withdraws_and_prefers_finished_result(self):
        with patch('check_translate_plugin.live_translation.monotonic', return_value=0) as clock:
            self.enqueue(1)
            operation, future = self.requests[0]
            preview = operation.keywords['on_partial']
            preview('今')
            preview('今天')
            self.assertEqual(self.slot.poll(), dict(event='translation_partial', segment_id=1,
                                                     revision=2, text='1', translated='今天'))
            preview('今天去')
            clock.return_value = 0.04
            self.assertIsNone(self.slot.poll())
            preview('')
            clock.return_value = 0.15
            self.assertEqual(self.slot.poll()['translated'], '')
            preview('待复核')
            future.set_result(('今天不去', '', {'attempts': 2}, 0.16))
            final = self.slot.poll()
            self.assertEqual((final['event'], final['translated'], final['translation_attempts']),
                             ('translation', '今天不去', 2))
            self.assertIsNone(self.slot.poll())

    def test_reset_discards_buffer_and_detaches_late_callback_even_for_reused_id(self):
        self.enqueue(1)
        operation, future = self.requests[0]
        old_preview = operation.keywords['on_partial']
        old_preview('重置前')
        self.slot.reset()
        self.assertIsNone(self.enqueue(1))
        old_preview('重置后')
        future.set_result(('旧翻译', '', {}, 0.1))
        self.assertIsNone(self.slot.poll())
        new_operation, _ = self.requests[1]
        new_operation.keywords['on_partial']('新源')
        old_preview('旧源')
        self.assertEqual(self.slot.poll()['translated'], '新源')

    def test_audio_gap_keeps_committed_queue_and_clears_context_for_next_sentence(self):
        self.enqueue(1)
        self.enqueue(2)
        self.slot.clear_context()
        self.enqueue(3)
        for segment, expected_context in ((1, ()), (2, ('1',)), (3, ())):
            operation, future = self.requests[segment - 1]
            self.assertEqual(operation.keywords['context'], expected_context)
            self.assertTrue(operation.keywords['current']())
            future.set_result(('译文', '', {}, 0.1))
            self.assertEqual(self.slot.poll()['segment_id'], segment)

    def test_question_evidence_is_local_to_recent_finals_and_the_same_source(self):
        def finish_sentence(segment, when):
            with patch('check_translate_plugin.live_translation.monotonic', return_value=when):
                self.enqueue(segment)
                operation, future = self.requests[-1]
                future.set_result(('译文', '', {}, 0.01))
                self.slot.poll()
            return operation.keywords

        finish_sentence(1, 0)
        finish_sentence(2, 28)
        self.slot.clear_context()
        after_gap = finish_sentence(3, 32)
        self.assertEqual(after_gap['context'], ())
        self.assertEqual(after_gap['question_evidence'], ('2',))
        finish_sentence(4, 33)
        finish_sentence(5, 34)
        recent = finish_sentence(6, 35)
        self.assertEqual(recent['context'], ('4', '5'))
        self.assertEqual(recent['question_evidence'], ('3', '4', '5'))
        self.assertEqual(finish_sentence(7, 64)['question_evidence'], ('5', '6'))
        self.slot.reset()
        self.assertEqual(finish_sentence(8, 65)['question_evidence'], ())


class TranslationDeliveryTests(unittest.TestCase):
    def test_reset_and_stop_detach_in_flight_translation_callbacks(self):
        release, started, delivered = threading.Event(), threading.Event(), threading.Event()
        received = []
        def display(epoch, update):
            received.append((epoch, update['translated']))
            delivered.set()
        def operation(text, *args, on_partial, **kwargs):
            started.set()
            self.assertTrue(release.wait(2))
            on_partial(text)
            return text, ''
        opts = Options(endpoint='http://localhost/v1', timeout=5)
        caption = dict(text='旧', segment_id=1, revision=1, asr_ms=0)
        with patch('check_translate_plugin.live_translation.translate', side_effect=operation):
            slot = LiveTranslation('', display)
            try:
                slot.enqueue(caption, opts, lambda: True, epoch=7)
                self.assertTrue(started.wait(2))
                slot.reset()  # A music reset may keep the same room epoch and sentence ID.
                slot.enqueue(dict(caption, text='新'), opts, lambda: True, epoch=7)
                release.set()
                self.assertTrue(delivered.wait(2))
                self.assertTrue(all(row == (7, '新') for row in received))
                slot.reset()
                release.clear()
                started.clear()
                slot.enqueue(dict(caption, text='停止后'), opts, lambda: True, epoch=8)
                self.assertTrue(started.wait(2))
                slot.close()
                count = len(received)
                release.set()
                slot.future.result(timeout=2)
                self.assertEqual(len(received), count)
            finally:
                release.set()
                slot.close()

    def test_timeout_arrives_while_no_asr_frames_are_consumed(self):
        release, delivered = threading.Event(), threading.Event()
        received = []
        def display(epoch, update):
            received.append((epoch, update))
            delivered.set()
        def operation(*args, on_partial, **kwargs):
            release.wait(2)
            on_partial('过时')
            return '过时', ''
        with patch('check_translate_plugin.live_translation.translate', side_effect=operation):
            slot = LiveTranslation('', display)
            try:
                slot.enqueue(dict(text='原文', segment_id=3, revision=1, asr_ms=0),
                             Options(endpoint='http://localhost/v1', timeout=.12), lambda: True, epoch=2)
                self.assertTrue(delivered.wait(2))
                release.set()
                slot.future.result(timeout=2)
                self.assertEqual(len(received), 1)
                epoch, update = received[0]
                self.assertEqual((epoch, update['event'], update['translated']), (2, 'translation', ''))
                self.assertIn('等待上限', update['warning'])
            finally:
                release.set()
                slot.close()


class ProcessGroupingTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows process naming only')
    def test_read_only_helper_directory_falls_back_after_one_denied_write(self):
        target = self.root / 'helper.exe'
        target.write_bytes(b'MZ fixture')
        group = HostProcess(target, name='fixture.exe')
        try:
            with patch.object(Path, 'mkdir', side_effect=PermissionError) as denied:
                executable = group.prepare()
            denied.assert_called_once()
            self.assertNotEqual(group.directory.parent, self.root)
            self.assertEqual(executable.read_bytes(), b'MZ fixture')
        finally:
            group.cleanup()

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    @unittest.skipUnless(os.name == 'nt', 'Windows process naming only')
    def test_host_named_wrapper_uses_and_removes_the_launch_image(self):
        target = self.root / 'helper.exe'
        target.write_bytes(b'MZ fixture')
        dependency = self.root / 'helper.dll'
        dependency.write_bytes(b'DLL fixture')
        group = HostProcess(target, name='DD监控室CE.exe', include_dlls=True)
        executable = group.prepare()
        self.assertEqual(executable.name, 'DD监控室CE.exe')
        self.assertEqual(executable.read_bytes(), target.read_bytes())
        self.assertEqual((group.directory / 'helper.dll').read_bytes(), dependency.read_bytes())
        directory = group.directory
        group.cleanup()
        self.assertFalse(directory.exists())

class Models(unittest.TestCase):
    def test_handoff_example_matches_the_current_options_schema_without_credentials(self):
        path = ROOT / 'tests/fixtures/live_translate_options.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        options = Options(**data)
        self.assertEqual(asdict(options), data)
        self.assertEqual(options.translation_mode, 'local')
        self.assertEqual(options.local_model.rsplit('/', 1)[-1], 'Qwen3-0.6B-Q8_0.gguf')
        self.assertEqual(options.local_server.rsplit('/', 1)[-1], 'llama-server.exe')
        self.assertEqual(options.endpoint, '')
        self.assertNotIn('api_key', data)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        for name in [*QWEN_FILES.values(), 'silero_vad.onnx',
                     *(f'tokenizer/{name}' for name in TOKENIZER_FILES)]:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes(b'test fixture')
        self.options = Options(model_dir=str(self.root), python=sys.executable, translation_mode='original')

    def tearDown(self):
        self.directory.cleanup()

    def test_complete_model_files_are_required(self):
        self.options.validate()
        (self.root / 'encoder.int8.onnx').unlink()
        with self.assertRaisesRegex(ValueError, 'Qwen3-ASR.*encoder.int8.onnx'):
            self.options.validate()

    def test_music_models_are_required_only_when_detection_is_enabled(self):
        self.options.validate()
        options = replace(self.options, music_detection=True, music_model_dir=str(self.root / 'music'))
        with self.assertRaisesRegex(ValueError, '音乐检测模型'):
            options.validate()
        music = self.root / 'music'
        music.mkdir()
        for name in ('model.int8.onnx', 'class_labels_indices.csv'):
            (music / name).touch()
        options.validate()

    def test_qwen_requires_tokenizer_as_well_as_weights(self):
        qwen = self.options
        for name in TOKENIZER_FILES:
            (self.root / 'tokenizer' / name).unlink()
        with self.assertRaises(ValueError):
            qwen.files()
        for name in TOKENIZER_FILES:
            (self.root / 'tokenizer' / name).touch()
        qwen.validate()

    def test_endpoint_credentials_are_rejected_and_qwen_supports_other_languages(self):
        for options in [replace(self.options, endpoint='file:///tmp/model'),
                        replace(self.options, endpoint='https://user:secret@example.com/v1'),
                        replace(self.options, endpoint='https://example.com/v1?key=secret')]:
            options = replace(options, translation_mode='api')
            with self.subTest(options=options), self.assertRaises(ValueError):
                options.validate()
        self.assertNotIn('api_key', asdict(self.options))
        replace(self.options, source_language='韩语').validate()

    def test_qwen_is_default_and_removed_engine_requires_migration(self):
        self.assertEqual(Options().engine, 'qwen3_asr')
        with self.assertRaisesRegex(ValueError, 'Qwen3-ASR'):
            replace(self.options, engine='reazon').validate()
        settings = with_bundled_defaults({'engine': 'reazon', 'model_dir': 'old-reazon-model'})
        self.assertEqual(settings['engine'], 'qwen3_asr')
        self.assertEqual(settings['model_dir'], '')

    def test_local_translation_requires_real_artifact_paths_and_gguf_header(self):
        model = self.root / 'translation.gguf'
        options = replace(self.options, translation_mode='local', local_server=sys.executable,
                          local_model=str(model))
        with self.assertRaises(ValueError):
            options.validate()
        model.write_bytes(b'not a GGUF')
        with self.assertRaises(ValueError):
            options.validate()
        model.write_bytes(b'GGUF test fixture')
        options.validate()
        replace(options, translation_mode='api', endpoint='https://example.com/v1', model='user-model').validate()

    def test_complete_bundled_artifacts_fill_only_missing_or_stale_paths(self):
        vendor = self.root / 'vendor'
        python = vendor / 'python' / 'python.exe'
        model_dir = vendor / 'models' / 'qwen3-asr-0.6b-int8'
        local_model = vendor / 'models' / 'Qwen3-0.6B-Q8_0.gguf'
        local_server = vendor / 'llama' / 'b12211' / 'llama-server.exe'
        for path in (python, local_model, local_server):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        model_dir.mkdir(parents=True)
        for name in (*QWEN_FILES.values(), 'silero_vad.onnx',
                     *(f'tokenizer/{name}' for name in TOKENIZER_FILES)):
            (model_dir / name).parent.mkdir(parents=True, exist_ok=True)
            (model_dir / name).touch()
        (self.root / 'custom.gguf').touch()
        settings = with_bundled_defaults(
            {'python': str(self.root / 'missing-python.exe'), 'translation_mode': 'api',
             'local_model': str(self.root / 'custom.gguf')}, self.root)
        self.assertEqual(settings['python'], str(python))
        self.assertEqual(settings['model_dir'], str(model_dir))
        self.assertEqual(settings['local_server'], str(local_server))
        self.assertEqual(settings['local_model'], str(self.root / 'custom.gguf'))
        self.assertEqual(settings['translation_mode'], 'api')
        self.assertEqual(with_bundled_defaults({}, self.root)['engine'], 'qwen3_asr')
        migrated = with_bundled_defaults({'engine': 'reazon', 'model_dir': 'old-model'}, self.root)
        self.assertEqual(migrated['model_dir'], str(model_dir))

    def test_host_headers_are_preserved_without_extra_referer(self):
        headers = {'User-Agent': 'test agent', 'Authorization': 'test-token'}
        command = audio_arguments('https://example.com/live.m3u8', headers)
        self.assertIn('Authorization: test-token\r\n', command[command.index('-headers') + 1])
        self.assertNotIn('Referer', command[command.index('-headers') + 1])
        self.assertEqual(headers, {'User-Agent': 'test agent', 'Authorization': 'test-token'})
        with self.assertRaises(ValueError):
            audio_arguments('https://example.com/live', {'Referer': 'x\r\nInjected: y'})

    def test_only_relayed_hls_accepts_segments_with_different_media_extensions(self):
        url = 'http://127.0.0.1:12345/resource.m3u8'
        command = audio_arguments(url, {}, relayed=True)
        self.assertEqual(command[command.index('-extension_picky') + 1], '0')
        self.assertLess(command.index('-extension_picky'), command.index('-i'))
        self.assertLess(command.index('-re'), command.index('-i'))
        self.assertEqual(command[command.index('-live_start_index') + 1], '-1')
        self.assertNotIn('-extension_picky', audio_arguments(url, {}))
        self.assertNotIn('-extension_picky', audio_arguments('http://127.0.0.1/live.ts', {}, relayed=True))


class RecognitionSetupTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        from check_translate_plugin import prepare_runtime
        self.prepare = prepare_runtime
        self.names = [*QWEN_FILES.values(), *(f'tokenizer/{name}' for name in TOKENIZER_FILES)]

    def tearDown(self):
        self.directory.cleanup()

    def test_complete_models_are_reused_without_downloading(self):
        model = self.root / 'qwen3-asr-1.7b-int8'
        for name in [*self.names, 'silero_vad.onnx']:
            path = model / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'fixture')
        digest = hashlib.sha256(b'fixture').hexdigest()
        with patch.object(self.prepare, 'RECOGNITION_FILES', dict.fromkeys(self.names, digest)), \
                patch.object(self.prepare, 'VAD_SHA256', digest), patch.object(self.prepare, 'download') as download:
            self.assertEqual(self.prepare.prepare_recognition(self.root), model)
            download.assert_not_called()

    def test_music_preparation_verifies_and_extracts_only_runtime_files(self):
        archive = self.root / self.prepare.MUSIC_ARCHIVE
        prefix = self.prepare.MUSIC_ARCHIVE.removesuffix('.tar.bz2') + '/'
        with tarfile.open(archive, 'w:bz2') as package:
            for name in ('model.int8.onnx', 'class_labels_indices.csv', 'test_wavs/private.wav'):
                item = tarfile.TarInfo(prefix + name)
                item.size = 4
                package.addfile(item, io.BytesIO(b'test'))
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'), patch.object(self.prepare, 'download') as fetch:
            self.prepare.prepare_music(self.root)
        fetch.assert_called_once()
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        files = dict.fromkeys(self.prepare.MUSIC_FILES, hashlib.sha256(b'test').hexdigest())
        with patch.object(self.prepare, 'MUSIC_SHA256', digest), patch.object(self.prepare, 'MUSIC_FILES', files), \
                patch.object(self.prepare, 'download') as download:
            directory = self.prepare.prepare_music(self.root)
            self.assertEqual({path.name for path in directory.iterdir()},
                             {'model.int8.onnx', 'class_labels_indices.csv'})
            self.assertEqual(self.prepare.prepare_music(self.root), directory)
            download.assert_not_called()


class ProtocolTests(unittest.TestCase):
    def test_delayed_playback_clock_starts_from_pcm_then_follows_audible_position(self):
        worker = EmbeddedRecognition(Options(playback_delay=8))
        pcm = bytes(32000)
        frame = HEADER.pack(len(pcm), False) + pcm
        try:
            with patch('check_translate_plugin.embedded_recognition.monotonic', return_value=50):
                worker.feed(frame, first_sample=16000)
                self.assertEqual(worker._estimated_position(), (-6., 'pcm'))
            with patch('check_translate_plugin.embedded_recognition.monotonic', return_value=51):
                self.assertEqual(worker._estimated_position(), (-5., 'pcm'))
                worker.set_playback_position(1.2)
            with patch('check_translate_plugin.embedded_recognition.monotonic', return_value=51.5):
                worker.feed(frame, first_sample=32000)
                self.assertEqual(worker._estimated_position(), (1.7, 'playback'))
                worker.reset_source()
                self.assertIsNone(worker._estimated_position())
        finally:
            worker.deleteLater()

    def test_embedded_pcm_capacity_does_not_shrink_with_small_pipe_reads(self):
        worker = EmbeddedRecognition(Options())
        try:
            for _ in range(50):
                audio = b'\0\0' * 320
                self.assertTrue(worker.feed(HEADER.pack(len(audio), False) + audio))
            self.assertEqual(worker.pending_bytes, 32000)
            self.assertEqual(worker.dropped_bytes, 0)
            worker._clear_frames()
        finally:
            worker.deleteLater()

    def test_audio_errors_are_bounded_classified_and_never_export_credentials(self):
        diagnostic = AudioDiagnostics()
        diagnostic.feed_error(b'x' * 20000)
        diagnostic.feed_error(b' https://private.example/?key=secret Server returned 40')
        diagnostic.feed_error(b'3 Forbidden Cookie: secret')
        self.assertLessEqual(len(diagnostic._tail), 8192)
        self.assertEqual(diagnostic.reason(), 'http_403')
        message = failure_message(diagnostic.reason(), 1)
        self.assertIn('403', message)
        self.assertNotIn('secret', message)
        diagnostic = AudioDiagnostics()
        diagnostic.feed_error(b'Connection timed out')
        self.assertEqual(diagnostic.reason(), 'timeout')

    def test_overload_is_bounded_and_next_delivered_frame_resets_vad(self):
        gate = AudioGate()
        self.assertIsNone(gate.frame(b'\0' * MAX_FRAME, MAX_PENDING))
        self.assertEqual(gate.dropped_bytes, MAX_FRAME)
        audio, reset = read_frame(io.BytesIO(gate.frame(b'\0\0', 0)))
        self.assertTrue(reset)
        self.assertEqual(audio, b'\0\0')
        self.assertFalse(read_frame(io.BytesIO(gate.frame(b'\0\0', 0)))[1])

    def test_bad_or_truncated_frames_do_not_allocate_unbounded_buffers(self):
        with self.assertRaises(ValueError):
            read_frame(io.BytesIO(HEADER.pack(MAX_FRAME + 2, False)))
        with self.assertRaises(EOFError):
            read_frame(io.BytesIO(HEADER.pack(4, False) + b'\0\0'))
        with self.assertRaises(ValueError):
            read_frame(io.BytesIO(HEADER.pack(1, False) + b'\0'))
        self.assertIsNone(read_frame(io.BytesIO()))


class TranslationTests(unittest.TestCase):
    def test_real_local_http_protocol_sends_text_only(self):
        received = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path, self.headers.get('Authorization'),
                                 json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                body = json.dumps({'choices': [{'message': {'content': '<think>hidden</think>你好'}}]}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *unused):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            options = Options(endpoint=f'http://127.0.0.1:{server.server_port}/v1', translation_mode='api')
            result, warning = translate('こんにちは', options, 'test-key')
            self.assertEqual((result, warning), ('你好', ''))
            self.assertEqual(received[0][0:2], ('/v1/chat/completions', 'Bearer test-key'))
            body = received[0][2]
            self.assertEqual(body['messages'][1]['content'], 'こんにちは')
            self.assertFalse(body['stream'])
            self.assertNotIn('audio', body)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_absolute_wait_limit_keeps_only_one_slow_request(self):
        release = threading.Event()
        calls = []
        def slow(text, options, key):
            calls.append(text)
            release.wait(2)
            return 'later', ''
        slot = TranslationSlot(Options(endpoint='http://localhost/v1', timeout=0.2, translation_mode='api'), operation=slow)
        try:
            self.assertEqual(slot.run('first')[0], '')
            for _ in range(10):
                self.assertEqual(slot.run('next')[0], '')
            self.assertEqual(calls, ['first'])
        finally:
            release.set()
            slot.future.result(timeout=2)
            slot.close()

    def test_failed_response_does_not_expose_credentials_or_body(self):
        def fail(*unused, **kwargs):
            raise OSError('secret-token https://secret.example.com/private')
        text, warning = translate('test', Options(endpoint='https://example.com/v1'), opener=fail)
        self.assertEqual(text, '')
        self.assertNotIn('secret', warning)

    def test_original_only_never_submits_translation_even_with_a_saved_endpoint(self):
        operation = Mock()
        slot = TranslationSlot(Options(translation_mode='original', endpoint='https://example.com/v1'), operation=operation)
        try:
            self.assertEqual(slot.run('speech')[0], '')
            operation.assert_not_called()
        finally:
            slot.close()

    def test_local_runtime_is_cpu_only_loopback_and_bounded(self):
        arguments = server_arguments(Options(local_model='small.gguf', threads=2), 12345)
        for option, value in [('--host', '127.0.0.1'), ('-ngl', '0'), ('-c', '1024'), ('-np', '1')]:
            self.assertEqual(arguments[arguments.index(option) + 1], value)


class LifecycleTests(unittest.TestCase):
    def test_api_profile_is_saved_on_hide_without_starting_and_restored_by_new_panel(self):
        self.plugin.open()
        panel = self.plugin.panel
        panel.translation_mode.setCurrentIndex(panel.translation_mode.findData('api'))
        panel.endpoint.setText('https://example.invalid/v1')
        panel.home_api_model.setText('provider-model')
        self.plugin._panel_hidden()
        self.assertEqual(self.settings['api_profile'], {'endpoint': 'https://example.invalid/v1', 'model': 'provider-model'})
        settings_module = sys.modules[spec.name + '.session_settings']
        restored = module.Panel(settings_module.panel_settings(self.context))
        self.assertEqual(restored.model.text(), 'provider-model')
        self.assertEqual(restored.home_api_model.text(), 'provider-model')
        self.assertIsNone(self.plugin.session.worker)
        restored.close(); restored.deleteLater()

    def setUp(self):
        self.window = QWidget()
        self.settings = {}
        self.entries = []
        self.show_workspace = Mock(side_effect=AssertionError('Translation must not replace the video wall'))
        self.context = SimpleNamespace(
            window=self.window, setting=lambda key, default: self.settings.get(key, default),
            set_setting=lambda key, value: self.settings.update({key: value}),
            register_workspace_control=lambda *args, **kwargs: self.entries.append((args, kwargs)) or True,
            show_workspace=self.show_workspace, log=Mock())
        self.plugin = module.LiveTranslate()
        self.plugin.on_load(self.context)

    def tearDown(self):
        self.plugin.on_unload()
        self.window.deleteLater()
        APP.processEvents()

    def test_load_is_lazy_and_stream_snapshots_are_independent(self):
        self.assertIsNone(self.plugin.session.worker)
        tile = QWidget(self.window)
        source = StreamSource('1', 'https://example.com/live', headers={'Referer': 'test'})
        payload = {'tile': tile, 'source': source}
        self.plugin.on_event('stream.resolved', payload)
        source.headers['Referer'] = 'changed'
        self.assertEqual(self.plugin.sources[tile].headers, {'Referer': 'test'})
        self.plugin.open(tile)
        self.assertEqual(self.plugin.panel.sources.count(), 1)
        self.plugin.on_event('tile.removed', {'tile': tile})
        self.assertIsNone(self.plugin.panel.sources.currentData())

    def test_workspace_entry_has_an_icon_for_the_left_rail(self):
        self.assertEqual(len(self.entries), 1)
        arguments, settings = self.entries[0]
        self.assertEqual(arguments[0], 'translate')
        button = arguments[1]
        self.assertEqual(button.text(), '实时翻译')
        self.assertFalse(button.icon().isNull())
        self.assertFalse(button.icon().pixmap(18, 18).isNull())

    def test_configuration_is_anchored_in_host_and_keeps_video_layout(self):
        self.window.resize(1200, 900)
        wall = QWidget(self.window)
        wall.setGeometry(20, 20, 1100, 800)
        self.window.show()
        wall.show()
        before = wall.geometry()
        self.plugin.open()
        APP.processEvents()
        panel = self.plugin.panel
        self.assertFalse(panel.isWindow())
        self.assertIs(panel.parentWidget(), self.plugin.popover)
        self.assertIs(self.plugin.popover.parentWidget(), self.window)
        self.assertTrue(self.window.rect().contains(self.plugin.popover.geometry()))
        self.assertTrue(wall.isVisible())
        self.assertEqual(wall.geometry(), before)
        self.assertLess(panel.width(), self.window.width())
        self.assertLess(panel.height(), self.window.height())
        self.show_workspace.assert_not_called()

    def test_selected_recognition_runtime_survives_the_options_round_trip(self):
        self.plugin.open()
        self.plugin.panel.python.setText('C:/fixture-runtime/Scripts/python.exe')
        settings = asdict(self.plugin.panel.options())
        panel = module.Panel(settings, self.window)
        try:
            self.assertEqual(panel.python.text(), 'C:/fixture-runtime/Scripts/python.exe')
            self.assertEqual(panel.options().python, settings['python'])
        finally:
            panel.deleteLater()

    def test_audio_failure_clears_host_caption_before_losing_the_tile(self):
        tile = QWidget(self.window)
        calls = []
        self.context.set_tile_caption = lambda *args, **kwargs: True
        self.context.clear_tile_caption = lambda target: calls.append(target) or True
        self.plugin.session.tile = weakref.ref(tile)
        self.plugin._caption('fixture original', 'fixture translation')
        audio = self.plugin.session.audio = QProcess(self.plugin.session)
        self.plugin.session._failed(audio, 'fixture failure')
        self.assertEqual(calls, [tile])
        self.assertIsNone(self.plugin._last_caption)
        self.assertIsNone(self.plugin.session.tile)

    def test_audio_failure_hides_the_fallback_caption(self):
        self.plugin._caption('fixture original', 'fixture translation')
        self.assertTrue(self.plugin.captions.isVisible())
        audio = self.plugin.session.audio = QProcess(self.plugin.session)
        self.plugin.session._failed(audio, 'fixture failure')
        self.assertFalse(self.plugin.captions.isVisible())
        self.assertIsNone(self.plugin._last_caption)

    def test_left_icon_toggles_and_reuses_configuration(self):
        self.window.show()
        button = self.entries[0][0][1]
        button.click()
        panel = self.plugin.panel
        self.assertTrue(panel.isVisible())

        panel.model.setText('retained-model')
        button.click()
        self.assertFalse(panel.isVisible())
        button.click()
        self.assertIs(self.plugin.panel, panel)
        self.assertTrue(panel.isVisible())
        self.assertEqual(panel.model.text(), 'retained-model')
        panel.close()
        self.assertFalse(panel.isVisible())
        button.click()
        self.assertTrue(panel.isVisible())

    def test_rail_selection_and_external_dismissal_keep_session_running(self):
        self.window.show()
        self.plugin.open()
        self.assertTrue(self.plugin.action.isChecked())
        with patch.object(self.plugin.session, 'stop') as stop:
            self.plugin.action.setChecked(False)
            self.assertFalse(self.plugin.popover.isVisible())
            self.plugin.open()
            self.plugin.popover.hide()
            self.assertFalse(self.plugin.action.isChecked())
            stop.assert_not_called()

    def test_hiding_configuration_does_not_stop_subtitles_or_session(self):
        self.window.show()
        button = self.entries[0][0][1]
        button.click()
        self.plugin._caption('original', 'translation')
        with patch.object(self.plugin.session, 'stop') as stop:
            button.click()
            self.assertFalse(self.plugin.panel.isVisible())
            self.assertTrue(self.plugin.captions.isVisible())
            button.click()
            self.plugin.panel.reject()
            self.assertFalse(self.plugin.panel.isVisible())
            self.assertTrue(self.plugin.captions.isVisible())
            stop.assert_not_called()

    def test_caption_prefers_host_overlay_and_clears_it_on_stop(self):
        tile = QWidget(self.window)
        calls = []
        self.plugin.session.tile = lambda: tile
        self.context.set_tile_caption = (
            lambda target, original, translated='', *, style=None, visible=True:
            calls.append((target, original, translated, style, visible)) or True)
        self.context.clear_tile_caption = lambda target: calls.append(('clear', target)) or True
        self.plugin._caption('原文', '译文')
        self.assertEqual(calls[0][0:3], (tile, '原文', '译文'))
        self.assertFalse(self.plugin.captions is not None and self.plugin.captions.isVisible())
        self.plugin.stop()
        self.assertEqual(calls[1], ('clear', tile))

    def test_caption_falls_back_when_the_host_has_no_caption_api(self):
        self.plugin._caption('原文', '译文')
        self.assertTrue(self.plugin.captions.isVisible())

    def test_stream_switch_replaces_the_active_source_without_stopping(self):
        tile = QWidget(self.window)
        self.plugin.session.tile = lambda: tile
        self.plugin.session._options = Options()
        source = StreamSource('1', 'https://example.com/new.flv')
        with patch.object(self.plugin.session, 'switch_source', return_value=True) as switch, \
                patch.object(self.plugin.session, 'stop') as stop:
            self.plugin.on_event('stream.resolved', {'tile': tile, 'source': source})
            switch.assert_called_once()
            stop.assert_not_called()
        self.assertEqual(self.plugin.sources[tile].url, source.url)

    def test_session_source_switch_keeps_the_recognition_owner_and_replaces_audio(self):
        session = self.plugin.session
        first = StreamSource('1', 'https://example.com/first.flv')
        second = StreamSource('1', 'https://example.com/second.flv')
        with patch.object(Options, 'validate'), \
                patch.object(session, '_build_source', return_value=(None, ['-i', 'first'])), \
                patch.object(session, '_start_recognition') as start:
            session.start(Options(translation_mode='api',
                                  endpoint='https://example.com/v1'),
                          'key', first, self.window, 'ffmpeg')
            start.assert_called_once()
        session.worker = Mock()
        session._recognition_is_ready = True
        with patch.object(session, '_build_source', return_value=(None, ['-i', 'second'])), \
                patch.object(session, '_restart_audio') as restart:
            self.assertTrue(session.switch_source(second))
            restart.assert_called_once_with(reset_source=True)
        self.assertEqual(session._arguments, ['-i', 'second'])
        session.stop()

    @unittest.skipUnless(secret_available(), 'Windows DPAPI only')
    def test_api_key_is_encrypted_and_loaded_after_panel_reopen(self):
        self.window.show()
        saved = protect('sk-local-test')
        self.settings['api_key_dpapi'] = saved
        self.plugin.open()
        self.assertEqual(self.plugin.panel.key.text(), 'sk-local-test')
        self.assertNotIn('sk-local-test', json.dumps(self.settings))
        self.plugin.panel.key.setText('sk-new-test')
        self.plugin._save_api_key()
        self.assertNotIn('sk-new-test', json.dumps(self.settings))
        self.plugin.panel.key.clear()
        self.plugin._save_api_key()
        self.assertEqual(self.settings['api_key_dpapi'], '')

    def test_room_menu_selects_source_even_when_configuration_is_open(self):
        self.window.show()
        tiles = [QWidget(self.window), QWidget(self.window)]
        for i, tile in enumerate(tiles):
            self.plugin.on_event('stream.resolved', {
                'tile': tile, 'source': StreamSource(str(i), 'https://example.com/live')})
        self.plugin.open(tiles[0])
        self.plugin.tile_actions(tiles[1])[0][1]()
        self.assertTrue(self.plugin.panel.isVisible())
        self.assertIs(self.plugin.panel.sources.currentData()(), tiles[1])

    def test_translation_mode_shows_only_its_own_fields_and_keeps_values(self):
        self.window.show()
        self.plugin.open()
        panel = self.plugin.panel
        panel.navigation.setValue('models')
        self.assertEqual(panel.translation_mode.currentData(), 'local')
        self.assertTrue(panel.local_group.isVisible())
        self.assertFalse(panel.api_group.isVisible())
        panel.local_model.setText('my-local-model.gguf')
        panel.translation_mode.setCurrentIndex(panel.translation_mode.findData('api'))
        self.assertFalse(panel.local_group.isVisible())
        self.assertTrue(panel.api_group.isVisible())
        panel.endpoint.setText('https://example.com/v1')
        panel.translation_mode.setCurrentIndex(panel.translation_mode.findData('local'))
        self.assertEqual(panel.options().local_model, 'my-local-model.gguf')
        self.assertEqual(panel.options().endpoint, 'https://example.com/v1')

    def test_panel_only_offers_qwen_recognition(self):
        self.plugin.open()
        panel = self.plugin.panel
        self.assertEqual(panel.engine.count(), 1)
        self.assertEqual(panel.options().engine, 'qwen3_asr')
        self.assertIn('模型未就绪', panel.engine.currentText())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in (*QWEN_FILES.values(), 'silero_vad.onnx',
                         *(f'tokenizer/{name}' for name in TOKENIZER_FILES)):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            panel.model_dir.setText(str(root))
            self.assertIn('模型已就绪', panel.engine.currentText())
            (root / 'encoder.int8.onnx').unlink()
            panel.model_dir.setText(str(root) + os.sep)
            self.assertIn('模型未就绪', panel.engine.currentText())

    def test_language_controls_match_the_running_session_snapshot(self):
        self.plugin.open()
        panel = self.plugin.panel
        panel.set_running(True)
        self.assertFalse(panel.source_language.isEnabled())
        self.assertFalse(panel.target_language.isEnabled())
        panel.set_running(False)
        self.assertTrue(panel.source_language.isEnabled())
        self.assertTrue(panel.target_language.isEnabled())

    def test_music_marker_is_single_line_even_in_translation_only_mode(self):
        from check_translate_plugin.music_detection import MUSIC_MARKER
        from check_translate_plugin.caption_style import CaptionStyle
        self.plugin.caption_style = CaptionStyle(mode='translation')
        tile = QWidget(self.window)
        self.plugin.session.tile = lambda: tile
        calls = []
        self.context.set_tile_caption = lambda *args, **kwargs: calls.append((args, kwargs)) or True
        self.plugin._caption(MUSIC_MARKER, '')
        self.assertEqual(calls[-1][0][1:3], (MUSIC_MARKER, ''))
        self.assertEqual(calls[-1][1]['style']['mode'], 'original')
        self.assertEqual(self.plugin.caption_style.text(MUSIC_MARKER, ''), (MUSIC_MARKER, ''))
        self.plugin._caption('こんにちは', '你好')
        self.assertEqual(calls[-1][1]['style']['mode'], 'translation')

    def test_music_skips_recognition_and_translation_then_speech_resumes(self):
        import numpy as np
        from check_translate_plugin.music_detection import MUSIC_MARKER
        worker = EmbeddedRecognition(Options(music_detection=True))
        transitions = iter((True, None, False))
        detector = SimpleNamespace(active=False, reset=Mock())
        def feed(_samples):
            changed = next(transitions)
            if changed is not None:
                detector.active = changed
            return changed
        detector.feed = feed
        frames = iter([(b'\0\0' * 1600, False, 0, None)] * 3)
        def next_frame():
            item = next(frames, None)
            if item is None:
                worker._stop.set()
            return item
        worker._next_frame = next_frame
        vad = SimpleNamespace(reset=Mock(), accept_waveform=Mock(),
                              empty=Mock(side_effect=(False, True)),
                              is_speech_detected=Mock(return_value=False),
                              front=SimpleNamespace(samples=np.zeros(24000), start=0), pop=Mock())
        original, captions = [], []
        worker.original.connect(lambda _worker, _epoch, text: original.append(text))
        worker.caption.connect(lambda _worker, _epoch, result: captions.append(result))
        translator = SimpleNamespace(reset=Mock(), poll=Mock(return_value=None),
                                     enqueue=Mock(return_value=None), close=Mock())
        with patch('check_translate_plugin.embedded_recognition._load_runtime', return_value=(np, Mock())), \
                patch('check_translate_plugin.embedded_recognition.MusicDetector', return_value=detector), \
                patch('check_translate_plugin.embedded_recognition.LiveTranslation', return_value=translator), \
                patch('check_translate_plugin.recognition.create_recognizer'), \
                patch('check_translate_plugin.recognition.create_vad', return_value=vad), \
                patch('check_translate_plugin.recognition.recognize', return_value='こんにちは') as recognize:
            worker._run()
        self.assertEqual(original, [MUSIC_MARKER, ''])
        self.assertEqual(len(captions), 1)
        self.assertEqual((captions[0]['text'], captions[0]['translated']), ('こんにちは', ''))
        recognize.assert_called_once()
        translator.enqueue.assert_called_once()
        self.assertEqual(translator.enqueue.call_args.args[0], captions[0])
        self.assertEqual(translator.reset.call_count, 2)
        self.assertEqual([len(call.args[0]) for call in vad.accept_waveform.call_args_list], [512] * 3)
        worker.deleteLater()

    def test_source_change_and_gap_during_music_still_clear_old_captions(self):
        import numpy as np
        for switch_source in (True, False):
            with self.subTest(switch_source=switch_source):
                worker = EmbeddedRecognition(Options(music_detection=True))
                detector = Mock(active=not switch_source)
                detector.feed.return_value = None
                translator = Mock()
                translator.poll.return_value = None
                pipeline = Mock()
                pipeline.feed.return_value = pipeline.poll.return_value = []
                def frames():
                    if switch_source:
                        worker.reset_source()
                    yield b'\0\0' * 1600, True, worker.source_epoch, None
                    worker._stop.set()
                    yield None
                worker._next_frame = frames().__next__
                texts, events, errors = [], [], []
                worker.original.connect(lambda _w, _e, text: texts.append(text))
                worker.caption.connect(lambda _w, _e, event: events.append(event))
                worker.failed.connect(lambda _w, error: errors.append(error))
                with patch('check_translate_plugin.embedded_recognition._load_runtime', return_value=(np, Mock())), \
                        patch('check_translate_plugin.recognition.create_recognizer'), \
                        patch('check_translate_plugin.recognition.create_vad'), \
                        patch('check_translate_plugin.embedded_recognition.MusicDetector', return_value=detector), \
                        patch('check_translate_plugin.embedded_recognition.SpeechPipeline', return_value=pipeline), \
                        patch('check_translate_plugin.embedded_recognition.LiveTranslation', return_value=translator):
                    worker._run()
                self.assertEqual((texts, events, errors), ([''], [], []))
                translator.reset.assert_called_once()
                translator.clear_context.assert_not_called()
                detector.reset.assert_called_once()
                worker.deleteLater()

    def test_delayed_audio_clock_counts_skipped_music_and_discarded_pcm(self):
        import numpy as np
        from check_translate_plugin.music_detection import MUSIC_MARKER
        worker = EmbeddedRecognition(Options(music_detection=True))
        audio = bytes(3200)
        frames = (0, 1600, 3200, 8000)
        for start in frames:
            self.assertTrue(worker.feed(HEADER.pack(len(audio), False) + audio, first_sample=start))
        def take():
            if worker._queue.empty():
                worker._stop.set()
                return None
            return worker._queue.get_nowait()
        worker._next_frame = take
        transitions = iter((True, None, False, None))
        detector = SimpleNamespace(active=False, reset=Mock())
        def music(_pcm):
            changed = next(transitions)
            if changed is not None:
                detector.active = changed
            return changed
        detector.feed = music
        events = []
        worker.caption.connect(lambda _w, _e, value: events.append(value))
        pipeline = Mock()
        pipeline.feed.return_value = pipeline.poll.return_value = []
        with patch('check_translate_plugin.embedded_recognition._load_runtime', return_value=(np, Mock())), \
                patch('check_translate_plugin.embedded_recognition.MusicDetector', return_value=detector), \
                patch('check_translate_plugin.embedded_recognition.SpeechPipeline', return_value=pipeline), \
                patch('check_translate_plugin.recognition.create_recognizer'), \
                patch('check_translate_plugin.recognition.create_vad'):
            worker._run()
        self.assertEqual([(row['event'], row['speech_pts'], row.get('text')) for row in events],
                         [('caption_reset', 0., MUSIC_MARKER), ('caption_reset', .2, ''), ('audio_gap', .5, None)])
        self.assertEqual([call.kwargs['first_sample'] for call in pipeline.feed.call_args_list], [3200, 8000])
        worker.deleteLater()

    def test_second_final_arrives_across_audio_gap_while_first_translation_is_blocked(self):
        import numpy as np
        worker = EmbeddedRecognition(Options(translation_mode='api', endpoint='http://localhost/v1', timeout=5))
        started, release = threading.Event(), threading.Event()
        events = []
        def translate_text(text, *args, **kwargs):
            started.set()
            if not release.wait(3):
                raise AssertionError('recognition blocked by translation')
            return '译文' + text, ''
        def frame():
            finals = [item for item in events if item['event'] == 'caption']
            if len(finals) == 1:
                self.assertTrue(started.wait(2))
            if len(finals) < 2:
                return b'\0\0' * 1600, len(finals) == 1, 0, None
            release.set()
            if len([event for event in events if event['event'] == 'translation']) == 2:
                worker._stop.set()
            elif time.monotonic() > deadline:
                self.fail('Both matching translations should arrive')
            time.sleep(.005)
            return None
        vad = Mock()
        vad.empty.side_effect = (False, True, False, True)
        vad.is_speech_detected.return_value = False
        type(vad).front = unittest.mock.PropertyMock(side_effect=[
            SimpleNamespace(samples=np.zeros(24000), start=n) for n in (0, 24000)])
        worker._next_frame = frame
        # This test runs the ASR loop synchronously without a GUI event loop.
        worker.caption.connect(lambda _w, _e, result: events.append(result), Qt.ConnectionType.DirectConnection)
        errors = []
        worker.failed.connect(lambda _w, message: errors.append(message))
        deadline = time.monotonic() + 6
        try:
            with patch('check_translate_plugin.embedded_recognition._load_runtime', return_value=(np, Mock())), \
                    patch('check_translate_plugin.live_translation.translate', side_effect=translate_text), \
                    patch('check_translate_plugin.recognition.create_recognizer'), \
                    patch('check_translate_plugin.recognition.create_vad', return_value=vad), \
                    patch('check_translate_plugin.recognition.recognize', side_effect=('こんにちは。', 'ありがとう。')):
                worker._run()
            self.assertEqual(errors, [])
            self.assertEqual([item['event'] for item in events],
                             ['caption', 'audio_gap', 'caption', 'translation', 'translation'])
            vad.reset.assert_called_once()
            for original, update in zip((events[0], events[2]), events[3:]):
                self.assertEqual(original['translated'], '')
                self.assertEqual(update['segment_id'], original['segment_id'])
                self.assertEqual(update['translated'], '译文' + original['text'])
        finally:
            release.set()
            worker.deleteLater()

    def test_translation_stream_and_final_arrive_while_next_asr_decode_is_running(self):
        import numpy as np
        worker = EmbeddedRecognition(Options(endpoint='http://localhost/v1', translation_mode='api', timeout=5))
        decoding, preview, completed = threading.Event(), threading.Event(), threading.Event()
        received = []
        def observe(_worker, epoch, update):
            received.append((epoch, update['event'], update['segment_id']))
            if update['event'] == 'translation_partial':
                preview.set()
            if update['event'] == 'translation':
                completed.set()
        def request(text, *args, on_partial, **kwargs):
            if text == '第一句':
                self.assertTrue(decoding.wait(2))
                on_partial('流式')
                self.assertTrue(preview.wait(2))
            return '完整', ''
        def decode(job, *args, **kwargs):
            if job == 2:
                decoding.set()
                self.assertTrue(completed.wait(2), 'Translation waited for the next ASR decode')
            return dict(event='caption', text='第一句' if job == 1 else '第二句', asr_ms=1, revision=1, segment_id=job)
        def frames():
            for _ in range(2):
                yield bytes(1024), False, 0, None
            worker._stop.set()
            yield None
        worker._next_frame = frames().__next__
        worker.caption.connect(observe, Qt.ConnectionType.DirectConnection)
        pipeline = Mock()
        pipeline.feed.side_effect = [[1], [2]]
        pipeline.process.side_effect = decode
        pipeline.poll.return_value = []
        try:
            with patch('check_translate_plugin.embedded_recognition._load_runtime', return_value=(np, Mock())), \
                    patch('check_translate_plugin.live_translation.translate', side_effect=request), \
                    patch('check_translate_plugin.embedded_recognition.SpeechPipeline', return_value=pipeline), \
                    patch('check_translate_plugin.recognition.create_recognizer'), \
                    patch('check_translate_plugin.recognition.create_vad'):
                worker._run()
            self.assertEqual(received[:4], [(0, 'caption', 1), (0, 'translation_partial', 1),
                                            (0, 'translation', 1), (0, 'caption', 2)])
        finally:
            worker.deleteLater()

    def test_complete_translation_stays_on_tile_then_latest_pair_replaces_it(self):
        session = self.plugin.session
        worker = session.worker = Mock(source_epoch=2)
        tile = QWidget(self.window)
        session.tile = weakref.ref(tile)
        self.plugin.group.sessions[tile] = session
        session.running.emit(True)
        values = []
        self.context.set_tile_caption = lambda target, ja, zh, **kwargs: values.append((target, ja, zh)) or True
        delivered = QSignalSpy(session.caption)
        def event(phase, segment, revision, text, translated=''):
            return dict(event='caption' if phase == 'final' else 'draft', phase=phase,
                        segment_id=segment, revision=revision, text=text, translated=translated)
        first = event('final', 1, 1, '第一句')
        session._recognition_caption(worker, 2, first)
        session._recognition_caption(worker, 2, dict(first, event='translation_partial', translated='译'))
        started = time.monotonic()
        session._recognition_caption(worker, 2, dict(first, event='translation', translated='译文一'))
        session._recognition_caption(worker, 2, event('draft', 2, 1, '第二句草稿'))
        self.assertEqual(values, [(tile, '第一句', ''), (tile, '第一句', '译 …'), (tile, '第一句', '译文一')])
        session._recognition_caption(worker, 2, event('final', 2, 2, '第二句', '译文二'))
        session._recognition_caption(worker, 2, event('draft', 2, 3, '迟到草稿'))
        session._recognition_caption(worker, 1, event('draft', 3, 1, '旧来源'))
        self.assertEqual(values[-1], (tile, '第一句', '译文一'))
        self.assertTrue(delivered.wait(3500))
        self.assertGreaterEqual(time.monotonic() - started, 1.99)
        self.assertEqual(values[-1], (tile, '第二句', '译文二'))
        self.assertEqual(len(values), 4)
        empty = event('final', 3, 1, '')
        empty.update(event='quality_review', warning='识别未返回正文')
        session._recognition_caption(worker, 2, empty)
        session._recognition_caption(worker, 2, event('draft', 3, 2, '空结果后的迟到草稿'))
        self.assertEqual(len(values), 4)
        self.assertEqual(session.samples[-1]['event'], 'quality_review')

    def test_streamed_pair_finishes_before_a_short_followup_takes_the_tile(self):
        session = self.plugin.session
        worker = session.worker = Mock(source_epoch=0)
        values = []
        session.caption.connect(lambda *pair: values.append(pair))
        delivered = QSignalSpy(session.caption)
        first = dict(event='caption', segment_id=4, revision=4, text='익숙한 맛', translated='')
        second = dict(first, segment_id=5, revision=2, text='흐흐흐.')
        preview = dict(first, event='translation_partial', translated='回到')
        done = dict(first, event='translation', translated='回到熟悉的味道。')
        session._reading_timer.setInterval(60)
        for item in (first, preview, second, dict(done, revision=3)):
            session._recognition_caption(worker, 0, item)
        self.assertEqual(values[-1], (first['text'], '回到 …'))
        session._recognition_caption(worker, 0, dict(preview, translated='回到熟悉'))
        self.assertEqual(values[-1], (first['text'], '回到熟悉 …'))
        session._recognition_caption(worker, 0, done)
        session._recognition_caption(worker, 0, dict(second, event='translation', translated='哈哈哈。'))
        self.assertEqual(values[-1], (first['text'], done['translated']))
        self.assertTrue(delivered.wait(1000))
        self.assertEqual(values[-1], (second['text'], '哈哈哈。'))
        self.assertEqual(len(values), 5)
        self.assertEqual([row['event'] for row in session.samples].count('caption'), 2)

    def test_interjection_can_arrive_before_the_first_translation_token(self):
        session = self.plugin.session
        worker = session.worker = Mock(source_epoch=0)
        values = []
        session.caption.connect(lambda *pair: values.append(pair))
        first = dict(event='caption', segment_id=1, revision=1, text='여러분, 저 갑니다.', translated='')
        sound = dict(first, segment_id=2, text='하.', audio_seconds=.36)
        for item in (first, sound, dict(first, event='translation_partial', translated='各位'),
                     dict(first, event='translation', translated='各位，我要走了。')):
            session._recognition_caption(worker, 0, item)
        self.assertEqual(values, [(first['text'], ''), (first['text'], '各位 …'),
                                  (first['text'], '各位，我要走了。')])
        self.assertFalse(session._finish_timer.isActive())
        self.assertTrue(session._reading_timer.isActive())

    def test_unfinished_preview_releases_the_next_sentence_without_reviving_old_text(self):
        session = self.plugin.session
        worker = session.worker = Mock(source_epoch=0)
        values = []
        session.caption.connect(lambda *pair: values.append(pair))
        delivered = QSignalSpy(session.caption)
        first = dict(event='caption', segment_id=1, revision=1, text='一', translated='')
        second = dict(first, segment_id=2, text='二')
        preview = dict(first, event='translation_partial', translated='预览')
        for action in ('deadline', 'failed', 'withdrawn', 'original', 'reset', 'newer'):
            with self.subTest(action=action):
                session._recognition_original(worker, 0, '')
                session.set_original_display(False)
                for item in (first, preview, second):
                    session._recognition_caption(worker, 0, item)
                self.assertEqual(values[-1], ('一', '预览 …'))
                if action == 'deadline':
                    self.assertTrue(delivered.wait(1000))
                elif action == 'failed':
                    session._recognition_caption(worker, 0, dict(first, event='translation'))
                elif action == 'withdrawn':
                    session._recognition_caption(worker, 0, dict(preview, translated=''))
                elif action == 'original':
                    session.set_original_display(True)
                elif action == 'reset':
                    session._recognition_original(worker, 0, '')
                else:
                    session._recognition_caption(worker, 0, dict(second, event='translation', translated='新译文'))
                expected = ('', '') if action == 'reset' else ('二', '新译文' if action == 'newer' else '')
                self.assertEqual(values[-1], expected)
                session._recognition_caption(worker, 0, dict(first, event='translation', translated='迟到'))
                self.assertEqual(values[-1], expected)

    def test_original_display_uses_latest_japanese_during_translation(self):
        tile = QWidget(self.window)
        self.plugin.sources[tile] = StreamSource('room', 'https://example.com/live', platform='bilibili')
        session = self.plugin.session
        worker = session.worker = Mock(source_epoch=0)
        session.tile = weakref.ref(tile)
        session._options = Options(translation_mode='api')
        self.plugin.group.sessions[tile] = session
        presentation = self.plugin.presentation
        presentation.edited(tile, {'mode': 'original'})
        session.running.emit(True)
        calls = []
        self.context.set_tile_caption = lambda target, ja, zh, **opts: calls.append((ja, opts['style']['mode'])) or True
        def send(segment, text, *, draft=False, translated=''):
            phase = 'draft' if draft else 'final'
            session._recognition_caption(worker, 0, dict(event='draft' if draft else 'caption', phase=phase,
                segment_id=segment, revision=1 if draft else 2, text=text, translated=translated))
        send(1, '一', translated='第一')
        send(2, '二', draft=True)
        self.assertEqual(calls[-1], ('二 …', 'original'))
        presentation.edited(tile, {'mode': 'both'})
        send(2, '二。', translated='第二')
        send(3, '三。', translated='第三')
        send(4, '四', draft=True)
        self.assertEqual(calls[-1], ('二。', 'both'))
        self.plugin._caption_style_changed(replace(presentation.style, mode='original'))
        self.assertEqual(calls[-1], ('四 …', 'original'))

    def test_completed_translation_precedes_later_draft_after_reading_time(self):
        session = self.plugin.session
        worker = session.worker = Mock(source_epoch=0)
        session._reading_timer.setInterval(50)
        values = []
        session.caption.connect(lambda *pair: values.append(pair))
        delivered = QSignalSpy(session.caption)
        first = dict(event='caption', phase='final', segment_id=1, revision=1, text='いいね', translated='真好')
        second = dict(first, segment_id=2, text='かわいい', translated='')
        draft = dict(event='draft', phase='draft', segment_id=3, revision=1, text='それ')
        for item in (first, second, dict(second, event='translation', translated='真可爱啊'), draft):
            session._recognition_caption(worker, 0, item)
        self.assertEqual(values, [('いいね', '真好')])
        self.assertTrue(delivered.wait(1000))
        self.assertEqual(values[-1], ('かわいい', '真可爱啊'))
        self.assertTrue(delivered.wait(1000))
        self.assertEqual(values[-1], ('それ …', ''))

    def test_source_reset_and_stop_discard_pending_caption(self):
        session = self.plugin.session
        worker = session.worker = Mock(source_epoch=0)
        session._reading_timer.setInterval(40)
        values = []
        session.caption.connect(lambda *pair: values.append(pair))
        final = dict(event='caption', segment_id=1, revision=1, text='第一句', translated='译文一')
        draft = dict(event='draft', phase='draft', segment_id=2, revision=1, text='旧草稿')
        for reset in ('recognition', 'switch', 'stop'):
            session._recognition_caption(worker, 0, final)
            session._recognition_caption(worker, 0, dict(final, segment_id=2, text='第二句', translated='译文二'))
            session._recognition_caption(worker, 0, dict(draft, segment_id=3))
            self.assertEqual(values[-1], ('第一句', '译文一'))
            if reset == 'recognition':
                session._recognition_original(worker, 0, '')
            elif reset == 'switch':
                session.tile = weakref.ref(self.window)
                session._options = Options()
                with patch.object(session, '_build_source', return_value=(None, [])):
                    session.switch_source(StreamSource('1', 'https://example.com/new.flv'))
            else:
                session.stop()
            count = len(values)
            QTest.qWait(80)
            self.assertEqual(len(values), count)
            self.assertNotIn(('旧草稿 …', ''), values)

    def test_translation_previews_reach_the_tile_without_recording_extra_sentences(self):
        session = self.plugin.session
        worker = session.worker = SimpleNamespace(source_epoch=3)
        values = []
        session.caption.connect(lambda *pair: values.append(pair))
        first = dict(event='caption', segment_id=2, revision=2, text='今日は行かない。', translated='')
        partial = dict(first, event='translation_partial', translated='今天')
        session._recognition_caption(worker, 3, first)
        session._recognition_caption(worker, 3, partial)
        session._recognition_caption(worker, 2, dict(partial, translated='旧来源'))
        session._recognition_caption(worker, 3, dict(partial, event='translation', translated=''))
        session._recognition_caption(worker, 3, partial)
        self.assertEqual(values, [(first['text'], ''), (first['text'], '今天 …'), (first['text'], '')])
        self.assertEqual([item['event'] for item in session.samples], ['caption', 'translation'])
        session.worker = None

    def test_local_translation_is_owned_and_late_ready_cannot_restart_stopped_session(self):
        session = self.plugin.session
        local = LocalTranslation(session)
        local.api_key = 'local-session-key'
        source = StreamSource('1', 'https://example.com/live')
        with patch.object(Options, 'validate'), \
                patch('check_translate_plugin.session.LocalTranslation', return_value=local), \
                patch.object(local, 'start') as start, patch.object(local, 'stop') as stop, \
                patch.object(session, '_start_recognition') as worker:
            session.start(Options(translation_mode='local'), 'api-secret', source, self.window, 'ffmpeg')
            start.assert_called_once()
            worker.assert_not_called()
            local.ready.emit('http://127.0.0.1:12345/v1')
            options, key, _ffmpeg, _arguments = worker.call_args.args
            self.assertEqual(options.endpoint, 'http://127.0.0.1:12345/v1')
            self.assertEqual(key, 'local-session-key')
            session.stop()
            stop.assert_called_once()
            local.ready.emit('http://127.0.0.1:12345/v1')
            self.assertEqual(worker.call_count, 1)

    def test_api_and_original_modes_do_not_start_the_local_model(self):
        session = self.plugin.session
        source = StreamSource('1', 'https://example.com/live')
        for mode in ('api', 'original'):
            with self.subTest(mode=mode), patch.object(Options, 'validate'), \
                    patch('check_translate_plugin.session.LocalTranslation') as local, \
                    patch.object(session, '_start_recognition') as worker:
                options = Options(translation_mode=mode, endpoint='https://example.com/v1')
                session.start(options, 'api-secret', source, self.window, 'ffmpeg')
                local.assert_not_called()
                self.assertIsNone(session.local)
                self.assertEqual(worker.call_args.args[1], 'api-secret' if mode == 'api' else '')
                session.stop()

    def test_every_platform_transport_uses_host_proxy_and_is_owned_by_session(self):
        session = self.plugin.session
        relay = SimpleNamespace(url='http://127.0.0.1:12345/live.m3u8', stop=Mock())
        for platform in ('bilibili', 'youtube', 'twitch', 'chzzk', 'other'):
            source = StreamSource('1', 'https://example.com/live.m3u8', platform=platform,
                                  headers={'Authorization': 'fixture-secret'})
            with self.subTest(platform=platform), patch.object(Options, 'validate'), \
                    patch('ddm.global_danmaku.request_proxy', return_value='http://proxy.invalid:8080') as proxy, \
                    patch('ddm.hls_proxy.HlsProxy', return_value=relay) as transport, \
                    patch.object(session, '_start_recognition') as worker:
                session.start(Options(translation_mode='original'), '', source, self.window, 'ffmpeg')
                proxy.assert_called_once_with(source.url)
                transport.assert_called_once_with(source.url, source.headers, 'http://proxy.invalid:8080')
                arguments = worker.call_args.args[-1]
                self.assertEqual(arguments[arguments.index('-i') + 1], relay.url)
                self.assertEqual(arguments[arguments.index('-rw_timeout') + 1], '30000000')
                self.assertEqual(arguments[arguments.index('-http_proxy') + 1], '')
                self.assertNotIn('-headers', arguments)
                self.assertNotIn(source.url, arguments)
                session.stop()
                self.assertIsNone(session._relay)
        self.assertEqual(relay.stop.call_count, 5)

    def test_actual_ffmpeg_reads_audio_through_explicit_host_proxy(self):
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            self.skipTest('FFmpeg is not on PATH')
        output = io.BytesIO()
        with wave.open(output, 'wb') as recording:
            recording.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            recording.writeframes(b'\0\0' * 16000)
        body, received = output.getvalue(), []
        class Proxy(BaseHTTPRequestHandler):
            def do_GET(self):
                received.append((self.path, self.headers.get('Authorization')))
                self.send_response(200)
                self.send_header('Content-Type', 'audio/wav')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *unused):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Proxy)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        session = self.plugin.session
        source = StreamSource('fixture', 'http://unreachable.invalid/live.wav', platform='youtube',
                              headers={'Authorization': 'fixture-secret'})
        relay = None
        try:
            with patch.object(Options, 'validate'), patch.object(session, '_start_recognition') as worker, \
                    patch('ddm.global_danmaku.request_proxy', return_value=f'http://127.0.0.1:{server.server_port}'):
                session.start(Options(translation_mode='original'), '', source, self.window, ffmpeg)
                relay = session._relay
                arguments = worker.call_args.args[-1]
                # A child-process proxy must not divert the loopback relay connection.
                environment = dict(os.environ, http_proxy='http://127.0.0.1:1')
                result = subprocess.run([ffmpeg, *arguments], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        env=environment, timeout=15)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(len(result.stdout), 32000)
                self.assertIn((source.url, 'fixture-secret'), received)
        finally:
            session.stop()
            if relay:
                relay._thread.join(timeout=2)
                self.assertFalse(relay._thread.is_alive())
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_actual_ffmpeg_decodes_relayed_mp4_segments_named_as_ts(self):
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            self.skipTest('FFmpeg is not on PATH')
        help_text = subprocess.check_output([ffmpeg, '-hide_banner', '-h', 'demuxer=hls'])
        if b'extension_picky' not in help_text:
            self.skipTest('FFmpeg does not enforce HLS extension matching')
        media = subprocess.check_output([
            ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error',
            '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono', '-t', '4',
            '-c:a', 'aac', '-movflags', 'frag_keyframe+empty_moov', '-f', 'mp4', 'pipe:1'])
        fragment = media.index(b'moof') - 4
        initialization, media = media[:fragment], media[fragment:]
        playlist = (b'#EXTM3U\n#EXT-X-VERSION:7\n#EXT-X-TARGETDURATION:4\n'
                    b'#EXT-X-MAP:URI="init.mp4"\n#EXTINF:4,\nopaque-segment\n#EXT-X-ENDLIST\n')
        class Media(BaseHTTPRequestHandler):
            def do_GET(self):
                listing = self.path == '/live.m3u8'
                body = playlist if listing else initialization if self.path == '/init.mp4' else media
                self.send_response(200)
                self.send_header('Content-Type', 'application/vnd.apple.mpegurl' if listing else 'application/octet-stream')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *unused):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Media)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        session = self.plugin.session
        relay = None
        try:
            source = StreamSource('fixture', f'http://127.0.0.1:{server.server_port}/live.m3u8')
            with patch('ddm.global_danmaku.request_proxy', return_value=None):
                relay, arguments = session._build_source(source)
            began = time.monotonic()
            decoded = subprocess.run([ffmpeg, *arguments], capture_output=True, timeout=15)
            self.assertEqual(decoded.returncode, 0, decoded.stderr.decode('utf-8', 'replace'))
            self.assertGreater(len(decoded.stdout), 100000)
            self.assertGreaterEqual(time.monotonic() - began, 3)
        finally:
            if relay is not None:
                relay.stop()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_audio_failure_records_safe_reason_and_stale_exit_cannot_stop_new_session(self):
        session = self.plugin.session
        self.plugin.open()
        audio = session.audio = QProcess(session)
        session._audio_started = time.monotonic()
        session._audio_diagnostics.feed_error(b'https://private.example/?key=secret Server returned 403 Forbidden')
        statuses = []
        session.status.connect(statuses.append)
        session._audio_finished(audio, 1, QProcess.NormalExit)
        record = session.samples[-1]
        self.assertEqual(record['event'], 'audio_exit')
        self.assertEqual(record['reason'], 'http_403')
        self.assertEqual(record['received_pcm_bytes'], 0)
        self.assertIn('403', statuses[-1])
        self.assertNotIn('secret', json.dumps(record))
        self.assertNotIn('secret', str(self.context.log.call_args))
        new_audio = session.audio = QProcess(session)
        session._audio_finished(audio, 1, QProcess.NormalExit)
        self.assertIs(session.audio, new_audio)
        session.stop()

    def test_negative_ffmpeg_exit_keeps_stderr_and_is_not_reported_as_start_failure(self):
        session = self.plugin.session
        audio = session.audio = QProcess(session)
        session._audio_started = time.monotonic()
        session._audio_diagnostics.feed_error(b'Invalid data found when processing input')
        statuses = []
        session.status.connect(statuses.append)
        session._audio_error(audio, QProcess.Crashed)
        self.assertIs(session.audio, audio)
        self.assertEqual(session.samples[-1]['error'], 'Crashed')
        session._audio_finished(audio, -1094995529, QProcess.CrashExit)
        self.assertEqual(session.samples[-1]['reason'], 'invalid_data')
        self.assertEqual(session.samples[-1]['exit_code'], -1094995529)
        self.assertIn('无法解析', statuses[-1])
        self.assertNotIn('无法启动', statuses[-1])

    def test_actual_ffmpeg_invalid_input_keeps_the_exit_diagnostic(self):
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            self.skipTest('FFmpeg is not on PATH')
        session = self.plugin.session
        statuses = []
        session.status.connect(statuses.append)
        with tempfile.TemporaryDirectory() as directory:
            invalid = Path(directory) / 'invalid.wav'
            invalid.write_bytes(b'not a media file')
            session.worker = Mock()
            session._recognition_is_ready = True
            session._ffmpeg_group = HostProcess(ffmpeg, include_dlls=True)
            session._arguments = ['-nostdin', '-hide_banner', '-loglevel', 'error',
                                  '-i', str(invalid), '-f', 's16le', 'pipe:1']
            session._start_audio()
            deadline = time.monotonic() + 10
            while session.audio is not None and time.monotonic() < deadline:
                QTest.qWait(5)
            self.assertIsNone(session.audio)
            exits = [row for row in session.samples if row['event'] == 'audio_exit']
            self.assertEqual(len(exits), 1)
            self.assertEqual(exits[0]['reason'], 'invalid_data')
            self.assertNotEqual(exits[0]['exit_code'], 0)
            self.assertIn('无法解析', statuses[-1])

    def test_start_failure_and_stale_process_error_are_handled_separately(self):
        session = self.plugin.session
        audio = session.audio = QProcess(session)
        statuses = []
        session.status.connect(statuses.append)
        session._audio_error(audio, QProcess.FailedToStart)
        self.assertIsNone(session.audio)
        self.assertIn('无法启动', statuses[-1])
        new_audio = session.audio = QProcess(session)
        count = len(session.samples)
        session._audio_error(audio, QProcess.Crashed)
        self.assertIs(session.audio, new_audio)
        self.assertEqual(len(session.samples), count)
        session.stop()

    def test_stale_recognition_event_cannot_display_a_caption(self):
        session = self.plugin.session
        events = []
        session.caption.connect(lambda *args: events.append(args))
        worker = Mock()
        worker.source_epoch = 2
        session.worker = worker
        session._recognition_original(worker, 1, 'stale')
        self.assertEqual(events, [])
        session._recognition_original(worker, 2, 'current')
        self.assertEqual(events, [('current', '')])
        session._recognition_caption(worker, 1, {'text': 'stale', 'translated': '旧源'})
        self.assertEqual(events, [('current', '')])
        session.worker = None

    def test_start_uses_embedded_recognition_and_does_not_spawn_a_python_process(self):
        session = self.plugin.session
        worker = Mock()
        worker.ready = Mock()
        worker.original = Mock()
        worker.caption = Mock()
        worker.failed = Mock()
        with patch('check_translate_plugin.session.EmbeddedRecognition', return_value=worker), \
                patch('check_translate_plugin.session.HostProcess') as helper:
            session._start_recognition(Options(translation_mode='original'), '', 'ffmpeg', [])
        self.assertIs(session.worker, worker)
        worker.start.assert_called_once_with()
        self.assertIsNone(session.audio)
        helper.assert_called_once_with('ffmpeg', include_dlls=True)
        with patch.object(session, '_start_audio') as start:
            session._recognition_ready(worker)
            start.assert_called_once_with()

    def test_metrics_history_is_bounded_and_contains_no_transcript(self):
        session = self.plugin.session
        for i in range(600):
            session._record({'event': 'fixture', 'sample': i})
        self.assertEqual(len(session.samples), 300)
        self.assertEqual(session.samples[0]['sample'], 300)

    def test_stop_reaps_ffmpeg_local_translation_and_recognition_thread(self):
        session = self.plugin.session
        local = session.local = LocalTranslation(session)
        worker = session.worker = EmbeddedRecognition(Options(translation_mode='original'), parent=session)
        processes = [QProcess(session), local.process]
        try:
            for process in processes:
                process.start(sys.executable, ['-c', 'import time; time.sleep(30)'])
                self.assertTrue(process.waitForStarted(3000))
            session.audio = processes[0]
            session.stop()
            self.assertTrue(all(process.state() == QProcess.NotRunning for process in processes))
            self.assertIsNone(session.worker)
            self.assertIsNone(session.audio)
            self.assertIsNone(session.local)
            self.assertFalse(worker.is_alive)
        finally:
            for process in processes:
                if process.state() != QProcess.NotRunning:
                    process.kill()
                    process.waitForFinished(1000)


class ActiveRecognitionStopTests(unittest.TestCase):
    def test_stop_keeps_gui_and_worker_alive_until_inference_returns(self):
        release = threading.Event()
        entered = threading.Event()

        def inference(_worker):
            entered.set()
            release.wait(2)

        window = QWidget()
        session = Session(window)
        with patch.object(EmbeddedRecognition, '_run', inference):
            worker = session.worker = EmbeddedRecognition(Options(), parent=session)
        watchdog = threading.Timer(1, release.set)
        try:
            worker.start()
            self.assertTrue(entered.wait(1))
            watchdog.start()
            self.assertFalse(session.stop())
            self.assertFalse(session.stop())
            self.assertTrue(worker.is_alive)
            self.assertIsNone(worker.parent())
            delivered = []
            QTimer.singleShot(0, lambda: delivered.append(True))
            APP.processEvents()
            self.assertEqual(delivered, [True])
            session.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)
            self.assertIsNone(worker.parent())
            replacement = Session()
            with patch.object(Options, 'validate'), patch.object(replacement, '_build_source') as source:
                with self.assertRaises(RuntimeError):
                    replacement.start(Options(), '', None, window, 'ffmpeg')
                source.assert_not_called()
            replacement.deleteLater()
        finally:
            release.set()
            watchdog.cancel()
            deadline = time.monotonic() + 2
            while worker.is_alive and time.monotonic() < deadline:
                QTest.qWait(5)
            self.assertFalse(worker.is_alive)
            QTest.qWait(80)
            window.deleteLater()
        EmbeddedRecognition.ensure_available()


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remaining])
