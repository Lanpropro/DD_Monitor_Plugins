"""GUI-thread resource ownership, bounded PCM delivery and stale-result rejection."""
from collections import deque
from dataclasses import replace
import time
import weakref

from PySide6.QtCore import QObject, QProcess, QTimer, Qt, Signal

from .options import audio_arguments
from .protocol import AudioGate, MAX_FRAME
from .embedded_recognition import EmbeddedRecognition
from .host_process import HostProcess
from .local_translation import LocalTranslation
from .audio_diagnostics import AudioDiagnostics, failure_message
from .caption_progress import CaptionProgress


class Session(QObject):
    caption = Signal(str, str)
    status = Signal(str)
    metrics = Signal(object)
    running = Signal(bool)
    stopping = Signal()

    def __init__(self, parent=None, *, recognition_group=None, begin_playback=None):
        super().__init__(parent)
        self.begin_playback = begin_playback
        self._sync = None
        self.worker = None
        self._recognition_group = recognition_group
        self.audio = None
        self.local = None
        self._relay = None
        self.tile = None
        self._options = None
        self._api_key = ''
        self._source = None
        self._source_key = None
        self._ffmpeg = None
        self._arguments = None
        self._recognition_is_ready = False
        self._gate = AudioGate()
        self._audio_diagnostics = AudioDiagnostics()
        self._audio_started = 0
        self._caption_progress = CaptionProgress()
        self._original_display = False
        self._pending_caption = None
        self._pending_complete = None
        self._reading_sequence = None
        self._reading_timer = QTimer(self)
        self._reading_timer.setSingleShot(True)
        self._reading_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._reading_timer.setInterval(2000)
        self._reading_timer.timeout.connect(self._show_pending_caption)
        self._next_source = None
        self._finish_timer = QTimer(self)
        self._finish_timer.setSingleShot(True)
        self._finish_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._finish_timer.timeout.connect(self._advance_source)
        self._ffmpeg_group = None
        self.samples = deque(maxlen=300)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._memory)

    def validate_options(self, options):
        if options.playback_delay and self.begin_playback is None:
            raise ValueError('当前宿主不支持字幕同步播放，请选择实时播放或更新宿主')
        options.validate()

    def start(self, options, api_key, source, tile, ffmpeg, *, shared_translation=None):
        self.validate_options(options)
        self.stop()
        EmbeddedRecognition.ensure_available(self._recognition_group)
        relay, arguments = self._build_source(source)
        self._options = options
        self._api_key = api_key if options.translation_mode == 'api' else ''
        self._source = source
        self._source_key = self._source_signature(source)
        self._relay = relay
        self._arguments = arguments
        self._ffmpeg = ffmpeg
        self.tile = weakref.ref(tile)
        self._gate = AudioGate()
        self.samples.clear()
        self._audio_diagnostics = AudioDiagnostics()
        self._record({'event': 'audio_transport', 'relayed': self._relay is not None})
        self.running.emit(True)
        self._timer.start()
        if options.translation_mode == 'local' and shared_translation is not None:
            endpoint, key = shared_translation
            self._start_recognition(replace(options, endpoint=endpoint, model='live-translate'), key,
                                    ffmpeg, arguments)
        elif options.translation_mode == 'local':
            local = self.local = LocalTranslation(self)
            local.ready.connect(lambda endpoint: self._local_ready(local, endpoint))
            local.failed.connect(lambda message: self._failed(local, message))
            self.status.emit('正在加载本地翻译模型…')
            local.start(options)
        else:
            self._start_recognition(options, api_key if options.translation_mode == 'api' else '', ffmpeg, arguments)

    def _build_source(self, source):
        if source is None:
            raise ValueError('直播源不可用，请重新取流')
        audio_arguments(source.url, dict(source.headers or {}))
        from ddm.global_danmaku import request_proxy
        from ddm.hls_proxy import HlsProxy
        relay = HlsProxy(source.url, dict(source.headers or {}), request_proxy(source.url))
        arguments = audio_arguments(relay.url, {}, relayed=True)
        return relay, arguments

    @staticmethod
    def _source_signature(source):
        headers = tuple(sorted((str(key), str(value))
                               for key, value in dict(source.headers or {}).items()))
        return (str(source.url), str(source.platform), str(source.room_id), str(source.channel),
                int(source.quality or 0), headers)

    def switch_source(self, source, *, glossary=()):
        if self._options is None or self.tile is None:
            return False
        signature = self._source_signature(source)
        if signature == self._source_key:
            return False
        relay, arguments = self._build_source(source)
        old_relay, self._relay = self._relay, relay
        self._source = source
        self._source_key = signature
        self._options = replace(self._options, glossary_language=self._options.target_language, glossary=glossary)
        self._arguments = arguments
        self._gate = AudioGate()
        self._tail = b''
        self._audio_diagnostics = AudioDiagnostics()
        self._reset_captions()
        self.caption.emit('', '')
        if old_relay is not None:
            old_relay.stop()
        self._record({'event': 'audio_transport', 'relayed': relay is not None,
                      'switched': True})
        if self._recognition_is_ready:
            self._restart_audio(reset_source=True)
        elif self.worker is not None:
            self.worker.reset_source(glossary=self._options.glossary)
            self.status.emit('直播源已切换，等待识别就绪')
        else:
            self.status.emit('直播源已切换，正在加载本地翻译模型')
        return True

    def _local_ready(self, local, endpoint):
        if self.local is local and self._options is not None:
            self._start_recognition(
                replace(self._options, endpoint=endpoint, model='live-translate'),
                local.api_key, self._ffmpeg, self._arguments)

    def _start_recognition(self, options, api_key, ffmpeg, arguments):
        if self.worker is not None:
            return
        self._recognition_is_ready = False
        worker = self.worker = EmbeddedRecognition(options, api_key, self, group=self._recognition_group)
        self._ffmpeg = ffmpeg
        self._arguments = arguments
        self._ffmpeg_group = HostProcess(ffmpeg, include_dlls=True)
        worker.ready.connect(self._recognition_ready)
        worker.original.connect(self._recognition_original)
        worker.caption.connect(self._recognition_caption)
        worker.failed.connect(self._recognition_failed)
        self.status.emit('正在加载本地识别模型…')
        worker.start()

    def _recognition_ready(self, worker):
        if self.worker is not worker:
            return
        self._recognition_is_ready = True
        self.status.emit('正在收听直播…')
        self._start_audio()

    def _start_audio(self):
        if not self._recognition_is_ready or self.worker is None or self.audio is not None:
            return
        self._audio_started = time.monotonic()
        audio = self.audio = QProcess(self)
        audio.readyReadStandardOutput.connect(lambda: self._read_audio(audio, self.worker))
        audio.readyReadStandardError.connect(lambda: self._read_audio_error(audio))
        audio.errorOccurred.connect(lambda error: self._audio_error(audio, error))
        audio.finished.connect(lambda code, status: self._audio_finished(audio, code, status))
        self._record({'event': 'audio_start'})
        try:
            program = self._ffmpeg_group.prepare()
        except OSError:
            self._failed(self.worker, '无法准备取流进程')
            return
        audio.setProgram(str(program))
        if self._ffmpeg_group.directory is not None:
            audio.setWorkingDirectory(str(self._ffmpeg_group.directory))
        arguments = self._arguments
        if self._options is not None and self._options.playback_delay:
            from .synchronized_playback import SynchronizedPlayback
            try:
                sync = self._sync = SynchronizedPlayback(self._options, self.begin_playback,
                                                         self.tile, self._source,
                                                         self.worker.set_playback_position, self)
            except OSError:
                self._failed(audio, '无法为字幕同步播放打开本机中继')
                return
            sync.caption.connect(self.caption)
            sync.measured.connect(self._record)
            sync.failed.connect(lambda message: self._failed(audio, message))
            arguments = sync.arguments(arguments)
        audio.setArguments(arguments)
        audio.start()

    def _restart_audio(self, *, reset_source=False):
        self._close_sync()
        audio, self.audio = self.audio, None
        if audio is not None:
            if audio.state() != QProcess.NotRunning:
                audio.kill()
                audio.waitForFinished(1000)
            audio.deleteLater()
        self._tail = b''
        self._gate = AudioGate()
        self._audio_diagnostics = AudioDiagnostics()
        if reset_source and self.worker is not None:
            self.worker.reset_source(glossary=self._options.glossary)
        self._start_audio()

    def _recognition_original(self, worker, epoch, text):
        if self.worker is worker and worker.source_epoch == epoch:
            self._reset_captions()
            self.caption.emit(text, '')

    def _reset_captions(self):
        self._finish_timer.stop()
        self._next_source = None
        self._reading_timer.stop()
        self._reading_sequence = None
        self._pending_caption = None
        self._pending_complete = None
        self._caption_progress.reset()

    def set_original_display(self, original):
        if original == self._original_display:
            return
        self._original_display = original
        if original:
            self._reading_timer.stop()
            self._pending_complete = None
            self._advance_source()
            self._show_pending_caption()

    def _advance_source(self):
        self._finish_timer.stop()
        source, self._next_source = self._next_source, None
        if source is not None:
            value = self._caption_progress.accept(source)
            if value:
                self._schedule_caption(value)

    def _accept_live_caption(self, result, original_only):
        progress = self._caption_progress
        event = result.get('event')
        segment = result.get('segment_id', 0)
        sequence = segment, result.get('revision', 0)
        if self._next_source is not None:
            if event in ('translation', 'translation_partial') and sequence == progress.visible_final:
                value = progress.accept(result)
                if value and value[1]:
                    self._schedule_caption(value)
                if progress.translation_done or not progress.translated:
                    self._advance_source()
                return ()
            pending = self._next_source
            if event != 'audio_gap' and sequence < (pending['segment_id'], pending.get('revision', 0)):
                return None
            self._advance_source()
        # A short follow-up can finish recognition just before the last few
        # translated words arrive. Keep only one waiting source, never a queue.
        # A very short interjection can overtake even the first token. Give
        # the preceding sentence time to arrive before displaying that sound.
        interjection = 0 < result.get('audio_seconds', 0) <= .6
        if (event == 'caption' and not result.get('translated') and segment > progress.final_segment
                and sequence > progress.sequence and progress.visible_final and not progress.translation_done
                and (progress.translated or interjection)
                and not (original_only or self._original_display or self._reading_timer.isActive())):
            self._next_source = result
            self._finish_timer.start(1100 if interjection else 350)
            return ()
        return progress.accept(result, original_only=original_only)

    def _schedule_caption(self, value):
        progress = self._caption_progress
        complete = progress.visible_final if value[1] and progress.translation_done else None
        if self._reading_timer.isActive() and complete == self._reading_sequence:
            # A rejected draft restored the pair that is still on screen.
            self._pending_caption = None
            self._pending_complete = None
            return
        self._pending_caption = value, complete
        if complete is not None:
            self._pending_complete = self._pending_caption
        if not self._reading_timer.isActive():
            self._show_pending_caption()

    def _show_pending_caption(self):
        next_caption = self._pending_complete or self._pending_caption
        if next_caption is None:
            return
        self._pending_complete = None
        if next_caption is self._pending_caption:
            self._pending_caption = None
        value, self._reading_sequence = next_caption
        if self._reading_sequence is not None and not self._original_display:
            self._reading_timer.start()
        self.caption.emit(*value)

    def _recognition_caption(self, worker, epoch, result):
        if self.worker is not worker or worker.source_epoch != epoch:
            return
        if result.get('event') == 'translation_skipped':
            self._record(result)
            return
        if self._sync is not None:
            self._sync.queue.add(result)
            if result['event'] in ('caption', 'translation', 'quality_review'):
                self._record({key: val for key, val in result.items()
                              if key not in ('text', 'translated', 'warning')})
                self.status.emit(result.get('warning') or '字幕同步播放中')
            return
        original_only = self._options is not None and self._options.translation_mode == 'original'
        value = self._accept_live_caption(result, original_only)
        if result.get('event') in ('translation_partial', 'audio_gap'):
            if value:
                self._schedule_caption(value)
            return
        if value is not None or result.get('event') == 'translation':
            self._record({key: val for key, val in result.items()
                          if key not in ('text', 'translated', 'warning')})
        if value is None:
            return
        if value:
            self._schedule_caption(value)
        self.status.emit(result.get('warning') or ('正在听取后续语句…' if result.get('phase') == 'draft' else '传译中'))

    def _recognition_failed(self, worker, message):
        if self.worker is worker:
            self._failed(worker, message)

    def _read_audio(self, audio, worker):
        data = bytes(audio.readAllStandardOutput())
        if self.audio is not audio or self.worker is not worker:
            return
        if data and not self._audio_diagnostics.received_bytes:
            self._record({'event': 'audio_first_pcm',
                          'elapsed_ms': round((time.monotonic() - self._audio_started) * 1000)})
        self._audio_diagnostics.received_bytes += len(data)
        # s16le may arrive split between samples. Keep at most one trailing byte.
        data = getattr(self, '_tail', b'') + data
        self._tail = data[-1:] if len(data) % 2 else b''
        data = data[:len(data) - len(self._tail)]
        for offset in range(0, len(data), MAX_FRAME):
            frame = self._gate.frame(data[offset:offset + MAX_FRAME], worker.pending_bytes)
            if frame is not None:
                if self._sync is None:
                    worker.feed(frame)
                else:
                    start = self._audio_diagnostics.received_bytes - len(self._tail) - len(data) + offset
                    worker.feed(frame, first_sample=start // 2)

    def _read_audio_error(self, audio):
        data = bytes(audio.readAllStandardError())
        if self.audio is audio:
            self._audio_diagnostics.feed_error(data)

    def _audio_error(self, audio, error):
        if self.audio is not audio:
            return
        self._record({'event': 'audio_process_error', 'error': error.name})
        # On Windows, FFmpeg's negative AVERROR exit codes also produce Crashed.
        # Wait for finished so stderr and the original exit code survive cleanup.
        if error == QProcess.Crashed:
            return
        message = ('无法启动音轨读取，请检查 FFmpeg' if error == QProcess.FailedToStart else
                   '音轨进程通信失败，请重试并导出资源记录')
        self._failed(audio, message)

    def _audio_finished(self, audio, code, status):
        if self.audio is not audio:
            return
        self._read_audio_error(audio)
        reason = self._audio_diagnostics.reason()
        self._record({'event': 'audio_exit', 'exit_code': code,
                      'crashed': status == QProcess.CrashExit, 'reason': reason,
                      'received_pcm_bytes': self._audio_diagnostics.received_bytes,
                      'elapsed_ms': round((time.monotonic() - self._audio_started) * 1000)})
        self._failed(audio, failure_message(reason, code))

    def _memory(self):
        rss = 0
        try:
            import psutil
            for process in (self.audio, self.local.process if self.local else None):
                if process is not None and process.processId():
                    rss += psutil.Process(process.processId()).memory_info().rss
        except (ImportError, OSError):
            rss = None
        except psutil.Error:
            rss = None
        dropped = self._gate.dropped_bytes
        if self.worker is not None:
            dropped += self.worker.dropped_bytes
        self._record({'event': 'resources', 'child_rss_bytes': rss,
                      'recognition_embedded': self.worker is not None,
                      'recognition_thread_alive': bool(self.worker and self.worker.is_alive),
                      'pending_pcm_bytes': self.worker.pending_bytes if self.worker else 0,
                      'dropped_audio_seconds': round(dropped / 32000, 2)})

    def _record(self, value):
        value = dict(value, monotonic_s=round(time.monotonic(), 3))
        self.samples.append(value)
        self.metrics.emit(value)

    def _failed(self, process, message):
        if process is self.worker or process is self.audio or process is self.local:
            self.stop()
            self.status.emit(message)

    def _close_sync(self):
        sync, self._sync = self._sync, None
        if sync is not None:
            sync.close()

    def stop(self):
        self._timer.stop()
        self.stopping.emit()
        # Invalidate first: finished/error signals from the old processes are stale.
        processes = (self.audio,)
        worker, self.worker = self.worker, None
        local, self.local = self.local, None
        relay, self._relay = self._relay, None
        ffmpeg_group, self._ffmpeg_group = self._ffmpeg_group, None
        self.audio = self.tile = None
        self._ffmpeg = self._arguments = None
        self._options = self._source = self._source_key = None
        self._api_key = ''
        self._recognition_is_ready = False
        self._reset_captions()
        self._close_sync()
        self._tail = b''
        if relay is not None:
            relay.stop()
        for process in processes:
            if process is not None:
                if process.state() != QProcess.NotRunning:
                    process.kill()
                    process.waitForFinished(1000)
                process.deleteLater()
        released = True
        if worker is not None:
            if not worker.stop():
                released = False
                self.status.emit('识别线程仍在退出，稍后释放本地模型')
            else:
                worker.deleteLater()
        if local is not None:
            local.stop()
            local.deleteLater()
        if ffmpeg_group is not None:
            ffmpeg_group.cleanup()
        self._audio_diagnostics = AudioDiagnostics()
        self.running.emit(False)
        return released and EmbeddedRecognition.available(self._recognition_group)
