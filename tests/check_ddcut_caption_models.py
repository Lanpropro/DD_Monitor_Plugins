"""DDCut model discovery and offline captions. No model download or account access."""
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch

from check_ddcut_ranges_chat import app, args, media, remainder
from ddcut_ranges_test import project_transcription as speech, project_translation as translation
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog


class CaptionModelsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)/'live_translate'
        self.model = self.root/'qwen3-asr-0.6b-int8'
        self.runtime = self.root/'runtime'
        for name in speech.REQUIRED:
            path = self.model/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        for name in ('sherpa_onnx', 'numpy'):
            (self.runtime/'Lib/site-packages'/name).mkdir(parents=True)
        self.job = media.Job('captions', 'test')
        self.cues = [dict(start=2, end=3.5, text='こんにちは')]

    def test_api_setup_is_opt_in_and_validates_destinations(self):
        from ddcut_ranges_test.subtitle_recognition import SubtitleApiDialog
        dialog = SubtitleApiDialog(None, {})
        speech_enabled, url, model, key = dialog.fields['speech']
        self.assertFalse(speech_enabled.isChecked() or dialog.fields['translation'][0].isChecked())
        speech_enabled.setChecked(True)
        key.setText('session-secret')
        for invalid in ['http://example.org/v1', 'https://example.org/v1?token=bad', 'https://user@example.org']:
            url.setText(invalid)
            dialog.apply()
            self.assertFalse(dialog.result())
            self.assertNotIn(key.text(), dialog.error.text())
        url.setText('https://example.org/v1')
        dialog.apply()
        self.assertEqual(set(dialog.services), {'speech'})
        self.assertEqual(dialog.services['speech']['model'], 'whisper-1')
        dialog.deleteLater()

    def test_api_segment_timing_and_translation_on_loopback(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import json
        import threading
        received = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                received.append((self.path, self.headers['Authorization'], body))
                if self.path.endswith('/transcriptions'):
                    payload = dict(segments=[dict(start=.25, end=1.2, text='こんにちは')])
                else:
                    payload = dict(choices=[dict(message=dict(content='你好'))])
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

        server = HTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        url = f'http://127.0.0.1:{server.server_port}/v1'
        asr = dict(url=url, key='speech-secret', model='speech-a')
        chat = dict(url=url, key='chat-secret', model='translator-b')

        def mix(_job, command, work):
            Path(command[-1]).write_bytes(bytes(601 * 32000))

        with patch.object(speech, 'duration', return_value=601), patch.object(speech, 'run_process', mix), \
                patch.object(speech, 'audio_command', side_effect=lambda *a, transcription_target: [transcription_target]):
            result = speech.transcribe_project(self.job, 'ffmpeg', {}, self.root/'work', '', '',
                mode='bilingual', target='zh', language='Japanese', speech_api=asr, translation_api=chat)
        self.assertEqual(result['cues'], [dict(start=.25,end=1.2,text='こんにちは\n你好'),
                                         dict(start=600.25,end=601,text='こんにちは\n你好')])
        self.assertEqual([path for path, _, _ in received],
                         ['/v1/audio/transcriptions']*2 + ['/v1/chat/completions']*2)
        self.assertEqual(received[0][1], 'Bearer speech-secret')
        self.assertIn(b'RIFF', received[0][2])
        self.assertIn(b'WAVEfmt ', received[0][2])
        self.assertIn(b'\r\nja\r\n', received[0][2])
        self.assertEqual(received[2][1], 'Bearer chat-secret')
        self.assertEqual(json.loads(received[2][2])['model'], 'translator-b')
        self.assertNotIn('secret', str(self.job.record()))

    def test_api_without_timecodes_preserves_error_and_cancellation(self):
        from ddcut_ranges_test import subtitle_api
        file = self.root/'empty.pcm'
        file.write_bytes(bytes(32000))
        with patch.object(subtitle_api,'post',return_value={'text':'no segments'}) as post:
            with self.assertRaisesRegex(RuntimeError, 'segments'):
                subtitle_api.recognize(self.job, file, dict(model='speech'), '', None)
            self.job.cancel.set()
            with self.assertRaises(media.Cancelled):
                subtitle_api.recognize(self.job, file, dict(model='speech'), '', None)
            post.assert_called_once()

    def install_translation(self):
        directory = self.root/'translation'
        (directory/'b12211').mkdir(parents=True)
        (directory/'b12211/llama-server.exe').touch()
        (directory/'Qwen3-0.6B-Q8_0.gguf').touch()

    def test_follow_saved_interpreter_paths_without_duplicate_configuration(self):
        from ddcut_ranges_test.subtitle_panel import SubtitlePanel
        server = self.root.parent/'tools'/'llama-server.exe'
        server.parent.mkdir()
        server.touch()
        weights = self.root.parent/'custom.gguf'
        weights.touch()
        shared = dict(model_dir=str(self.model), python=str(self.runtime), local_model=str(weights),
                      local_server=str(server), setup_directory=str(self.root))
        context = SimpleNamespace(live_translation_model_paths=lambda: shared)
        preferences = {}
        editor = SimpleNamespace(workspace=SimpleNamespace(owner=SimpleNamespace(context=context)),
                                 hub=SimpleNamespace(preferences=preferences))
        panel = SimpleNamespace(editor=editor)
        paths, snapshot = SubtitlePanel.recognition_paths(panel)
        self.assertEqual(paths, (str(self.model), str(self.runtime)))
        self.assertEqual(translation.translation_files(paths[0], snapshot[2]), (server, weights))
        self.assertEqual(preferences, {})
        dialog = speech.RecognitionSetup(None, *paths, shared=snapshot, mode='bilingual')
        self.addCleanup(dialog.close)
        dialog.save()
        self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
        changed = self.model.rename(self.root/'custom-recognizer')
        shared['model_dir'] = str(changed)
        self.assertEqual(SubtitlePanel.recognition_paths(panel)[0][0], str(changed))
        preferences['project_transcription'] = dict(model='manual', python='pinned')
        self.assertEqual(SubtitlePanel.recognition_paths(panel)[0], ('manual', 'pinned'))
        weights.unlink()
        speech.validate_runtime(str(changed), str(self.runtime))
        with self.assertRaisesRegex(ValueError, '翻译模型'):
            speech.validate_runtime(str(changed), str(self.runtime), 'bilingual', snapshot[2])

    def test_setup_root_only_and_old_host(self):
        self.assertIsNone(speech.interpreter_models(object()))
        shared = dict(setup_directory=str(self.root), model_dir='missing', python='old')
        context = SimpleNamespace(live_translation_model_paths=lambda: shared)
        self.assertEqual(speech.interpreter_models(context), (str(self.model), str(self.runtime), None))
        shared.clear()
        self.assertIsNone(speech.interpreter_models(context))

    def test_detect_standard_root_and_keep_explicit_paths(self):
        paths = str(self.model), str(self.runtime)
        with patch.object(speech.QStandardPaths, 'writableLocation', return_value=str(self.root.parent)):
            self.assertEqual(speech.recognition_paths({}), paths)
            self.assertEqual(speech.recognition_paths({'model': 'manual', 'python': 'custom'}), ('manual', 'custom'))
            speech.validate_runtime(*paths, mode='original')
            with self.assertRaisesRegex(ValueError, '翻译模型'):
                speech.validate_runtime(*paths, mode='bilingual')
            self.install_translation()
            speech.validate_runtime(*paths, mode='translated')
            (self.model/'silero_vad.onnx').unlink()
            self.assertEqual(speech.recognition_paths({}), ('', ''))

    def test_single_folder_fills_model_and_runtime_and_reports_missing_translation(self):
        dialog = speech.RecognitionSetup(None, '', '', mode='bilingual')
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(dialog.close)
        dialog.show()
        dialog.connect_button.click()
        picker = dialog.picker
        self.assertIsInstance(picker, QFileDialog)
        self.assertEqual(picker.fileMode(), QFileDialog.Directory)
        picker.selectFile(str(self.root))
        picker.accept()
        app.processEvents()
        self.assertEqual(dialog.paths(), (str(self.model), str(self.runtime)))
        self.assertIn('未找到本地翻译', dialog.error.text())
        dialog.save()
        self.assertNotEqual(dialog.result(), dialog.DialogCode.Accepted)
        self.install_translation()
        dialog.select_root(self.root)
        self.assertIn('Qwen3-0.6B', dialog.error.text())
        if args.screenshots:
            args.screenshots.mkdir(exist_ok=True, parents=True)
            dialog.grab().save(str(args.screenshots/'caption-models.png'))
        dialog.save()
        self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)

    def test_switch_recognizer_under_one_root(self):
        import shutil
        larger = self.root/'qwen3-asr-1.7b-int8'
        shutil.copytree(self.model, larger)
        dialog = speech.RecognitionSetup(None, '', '')
        self.addCleanup(dialog.close)
        dialog.select_root(self.root)
        self.assertEqual(dialog.choice.count(), 2)
        self.assertEqual(dialog.paths()[0], str(larger))
        dialog.choice.setCurrentIndex(1)
        dialog.choice.activated.emit(1)
        self.assertEqual(dialog.paths(), (str(self.model), str(self.runtime)))
        with self.assertRaisesRegex(ValueError, '原声语言'):
            speech.transcribe_project(self.job, 'ffmpeg', {}, self.root/'work', *dialog.paths(), language='invalid')

    def test_original_skips_translation_and_packaged_host_uses_installed_wheels(self):
        with patch.object(speech, 'duration', return_value=3.0), patch.object(speech, 'audio_command'), \
                patch.object(speech, 'run_process') as process, patch.object(speech, 'transcribe', return_value=self.cues) as asr, \
                patch.object(speech, 'translate_cues') as translate, patch.object(sys, 'frozen', True, create=True):
            result = speech.transcribe_project(self.job, 'ffmpeg', {}, self.root/'work', str(self.model), str(self.runtime))
            self.assertEqual(result['cues'], [dict(start=2, end=3, text='こんにちは')])
            process.assert_called_once()
            self.assertEqual(asr.call_args.kwargs['libraries'], self.runtime/'Lib/site-packages')
            self.assertEqual(asr.call_args.kwargs['language'], '')
            translate.assert_not_called()

    def test_translation_modes_preserve_times_and_use_selected_target(self):
        with patch.object(translation, '_server', return_value=nullcontext((1001, 'token'))), \
                patch.object(translation, '_request', return_value='Hello') as request:
            for mode, expected in [('translated', 'Hello'), ('bilingual', 'こんにちは\nHello')]:
                updates = []
                result = translation.translate_cues(self.job, self.cues, self.model, mode, 'en', publish=updates.append)
                self.assertEqual(updates, result)
                self.assertEqual(result, [dict(start=2, end=3.5, text=expected)])
                self.assertIn('英语', request.call_args.args[2]['messages'][0]['content'])
            self.assertEqual(self.cues[0]['text'], 'こんにちは')

    def test_draft_correction_survives_translation_and_single_commit(self):
        from ddcut_ranges_test.transcript_draft import TranscriptDraft
        from ddcut_ranges_test import project
        draft = TranscriptDraft()
        data = project.new_project(free_tracks=True)
        data['media']['sample'] = dict(path='sample', duration=5, title='sample', type='audio', has_audio=True)
        project.place_media(data, 'sample', 0, length=5)
        for cue in self.cues:
            draft.incoming.put(cue)
        self.assertTrue(draft.drain())
        row = draft.preview(data)['subtitles'][0]
        draft.edits[row['id']] = (row['text'], '校对')
        self.assertFalse(data.get('subtitles'))
        result = dict(self.cues[0], text='こんにちは\nHello')
        draft.incoming.put(result)
        draft.drain()
        self.assertEqual(draft.preview(data)['subtitles'][0]['text'], '校对\nHello')
        self.assertEqual(speech.apply_transcript(data, [result], draft), 1)
        final = data['subtitles'][0]
        self.assertEqual(final['text'], '校对\nHello')
        self.assertEqual(row['id'], final['id'])
        self.assertNotIn('draft', final)
        self.assertNotIn('origin', final)

    def test_server_shutdown_after_cancel_and_no_partial_results_on_failure(self):
        self.install_translation()
        with patch.object(translation.subprocess, 'Popen') as launch, patch.object(translation, '_request') as request:
            process = launch.return_value
            process.poll.return_value = None
            request.side_effect = [True, TimeoutError()]
            with self.assertRaisesRegex(RuntimeError, '翻译失败'):
                translation.translate_cues(self.job, self.cues, self.model, 'translated', 'zh')
            command = launch.call_args.args[0]
            self.assertEqual(command[command.index('--host') + 1], '127.0.0.1')
            self.assertIn('--api-key', command)
            process.terminate.assert_called_once()
            process.wait.assert_called_once()
            self.assertEqual(self.cues[0]['text'], 'こんにちは')
            def cancelled(*args):
                self.job.cancel.set()
                return True
            request.side_effect = cancelled
            with self.assertRaises(media.Cancelled):
                translation.translate_cues(self.job, self.cues, self.model, 'translated', 'zh')
            self.assertEqual(process.terminate.call_count, 2)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remainder])
