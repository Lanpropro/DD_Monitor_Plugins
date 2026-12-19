"""Audio-clock project preview; raw video and graphics never require preview encoding."""
from copy import deepcopy
import ctypes
from itertools import groupby
import logging
import time
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, Qt, QTimer
from PySide6.QtGui import QImage, QPainter

from .chat import load_events
from .chat_scene import ChatScene
from .project import duration, placed_clips, validate
from .project_track_state import enabled_layers
from .project_effects import effect_frame, transition_map
from .project_audio import AudioClock, audio_signature
from .project_media import ProjectGraphics
from .project_video import VideoFrames
from .subtitle_render import SubtitleGraphics

logger = logging.getLogger(__name__)


def main_source_keys(clips):
    """A split inside one continuous source only needs one main decoder."""
    keys = {}
    previous = None
    for clip in clips:
        if (previous is None or previous['source'] != clip['source']
                or abs(previous['end']-clip['start']) > .000001):
            key = ('main', clip['id'])
        keys[clip['id']] = key
        previous = clip
    return keys


class PreviewCore:
    """Preserve native window/OSD input while exposing the project's audio clock."""
    def __init__(self, runtime, display):
        object.__setattr__(self, 'runtime', runtime)
        object.__setattr__(self, 'display', display)

    def __getattr__(self, key):
        runtime = self.runtime
        if key == 'time_pos':
            return runtime.position if runtime.ready else None
        if key == 'pause':
            return not runtime.want_play
        if key == 'mute':
            return runtime.muted
        if key == 'eof_reached':
            return runtime.ended
        if self.display is not None:
            return getattr(self.display, key)
        if key == 'osd_dimensions':
            return None
        raise AttributeError(key)

    def __setattr__(self, key, value):
        if key == 'pause':
            self.runtime.play(not value)
        elif key == 'mute':
            self.runtime.set_mute(value)
        else:
            setattr(self.display, key, value)

    def seek(self, stamp, reference='absolute+exact'):
        self.runtime.seek(stamp if reference.startswith('absolute') else self.runtime.position+stamp)

    def command(self, *args, **kwargs):
        if self.display is not None:
            return self.display.command(*args, **kwargs)
        raise RuntimeError('当前预览没有原生显示窗口')

    def observe_property(self, *args):
        if self.display is not None:
            return self.display.observe_property(*args)

    def register_key_binding(self, *args):
        if self.display is not None:
            return self.display.register_key_binding(*args)

    def overlay_add(self, *args):
        if self.display is not None:
            return self.display.overlay_add(*args)

    def overlay_remove(self, *args):
        if self.display is not None:
            return self.display.overlay_remove(*args)

    def terminate(self):
        self.runtime.close()
        if self.display is not None:
            self.display.terminate()
            object.__setattr__(self, 'display', None)
            self.runtime.display = None


class ProjectPreview(QObject):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor, self.widget = editor, editor.preview
        self.project, self.display, self.clock = None, None, None
        self.sources, self.images, self.scenes = {}, {}, {}
        self.main_source_keys = {}
        self.layer_source_keys, self.following_video = {}, {}
        self.transitions = {}
        self.audio_key = None
        self.trim = self.trim_source = None
        self.ready, self.preparing, self.closed = False, True, False
        self.want_play, self.muted, self.ended = False, editor.muted.isChecked(), False
        self.rate = editor.playback_rate.rate()
        self.volume = editor.volume.value() if hasattr(editor, 'volume') else 50
        self.stamp, self.pending_seek, self.seek_changed = 0, None, 0
        self.last_frame, self.buffer, self.frame_signature = None, None, None
        self.error, self.frame_ready = '', False
        self.recovering = False
        self.last_recovery = None
        self.retry_timer = QTimer(self, singleShot=True, interval=500)
        self.retry_timer.timeout.connect(self.retry_preview)
        self.generation = 0
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.tick)

    @property
    def position(self):
        if self.ended and self.project:
            return duration(self.project)
        if self.pending_seek is not None:
            return self.pending_seek
        return self.clock.position if self.clock else self.stamp

    def set_project(self, project, *, force=False):
        self.retry_timer.stop()
        if force:
            self.recovering = False
            self.last_recovery = None
        validate(project)
        for item in project['clips']+project['layers']:
            if item.get('source') and not Path(project['media'][item['source']]['path']).is_file():
                raise FileNotFoundError('来源文件缺失，请重新定位：'+item['source'])
        force = force or bool(self.error)
        previous_size = self.project['render'] if self.project else None
        self.stamp = min(self.position, max(0, duration(project)-.001))
        self.project = deepcopy(project)
        self.main_source_keys = main_source_keys(self.project['clips'])
        self.layer_source_keys, self.following_video = {}, {}
        layers = enabled_layers(self.project)
        self.transitions = transition_map(layers)
        videos = sorted((row for row in layers if row[0]['kind'] == 'video'),
                        key=lambda row: (row[0]['track'], row[1]))
        for _, rows in groupby(videos, key=lambda row: row[0]['track']):
            previous = None
            for item, start, end in rows:
                key = ('overlay', item['id'])
                if previous:
                    before, stop, previous_key = previous
                    if (abs(stop - start) < .000001 and before['source'] == item['source']
                            and bool(before.get('contain')) == bool(item.get('contain'))
                            and abs(before['in'] + before['duration']*before['speed'] - item['in']) < .000001):
                        key = previous_key
                    elif self.project.get('free_tracks'):
                        self.following_video[before['id']] = item
                self.layer_source_keys[item['id']] = key
                previous = item, end, key
        self.error, self.ended = '', False
        self.generation += 1
        self.scenes.clear()
        if force:
            self.images.clear()
            for source in self.sources.values():
                source.close()
            self.sources.clear()
        if force or self.display is None or previous_size != project['render']:
            self.create_display()
            self.buffer = None
        key = audio_signature(project)
        if force or self.clock is None or key != self.audio_key:
            self.audio_key = key
            self.pending_seek, self.seek_changed = self.stamp, 0
            self.preparing, self.ready = True, False
            if self.clock:
                self.clock.core.pause = True
        self.timer.start()
        self.tick()

    def create_display(self):
        render = self.project['render']
        folder = self.editor.hub.root/'project_frames'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder/f'canvas-{render["width"]}x{render["height"]}.png'
        if not path.is_file():
            width = 320
            blank = QImage(width, max(2, round(width*render['height']/render['width'])), QImage.Format_RGB32)
            blank.fill(Qt.black)
            if not blank.save(str(path)):
                raise OSError('无法创建预览画布')
        # Detach the proxy before recycling only the display; the audio clock stays alive.
        if isinstance(self.widget.core, PreviewCore):
            self.widget.core = self.display
        self.editor.stage.clear()
        self.widget.load(str(path))
        self.display = self.widget.core
        if self.display is not None:
            self.display.pause = True
            self.display.mute = True
            self.display.image_display_duration = 'inf'
        self.widget.core = PreviewCore(self, self.display)
        self.widget.chat.enabled = False
        self.editor.stage.attach()

    def seek(self, stamp):
        # set_project() may still be waiting for a readable source. Keep the
        # requested position so that a successful prepare starts at this point.
        self.stamp = max(0, stamp) if self.project is None else max(0, min(duration(self.project), stamp))
        self.pending_seek, self.seek_changed = self.stamp, time.monotonic()
        if self.error:
            if self.retry_timer.isActive():
                self.retry_timer.start()
            return
        if self.clock and not self.preparing:
            try:
                self.clock.core.pause = True
            except Exception as error:
                self.fail(error, 'seek')
                return
        self.preparing, self.ready, self.ended = True, False, False
        if not self.editor.timeline.scrubbing:
            self.tick()

    def play(self, value):
        self.want_play = bool(value)
        if value and self.ended:
            self.seek(0)
        if self.clock and not value:
            self.clock.core.pause = True
            self.stamp = self.clock.position
        self.tick()

    def set_mute(self, value):
        self.muted = bool(value)
        if self.clock:
            self.clock.core.mute = self.muted

    def set_volume(self, value):
        self.volume = value
        if self.clock:
            self.clock.core.volume = value

    def set_rate(self, value):
        self.rate = value
        if self.clock:
            self.clock.core.speed = value

    def source_frame(self, key, info, stamp, speed, width, height, *, contain=False, playing=False):
        source = self.sources.get(key)
        if source is not None and source.path != info['path']:
            source.close()
            source = None
        if source is None:
            source = VideoFrames(info['path'], self.widget.source_url, contain=contain)
            source.path = info['path']
            self.sources[key] = source
        return source.frame(stamp, playing, speed * self.rate, width, height)

    def set_trim(self, target):
        if target is None and self.trim_source is not None:
            self.trim_source.close()
            self.trim_source = None
        if target is not None and self.trim is None and self.clock:
            self.clock.core.pause = True
        self.trim = target

    def draw_trim(self, frame, width, height):
        path, stamp, _, _ = self.trim
        if self.trim_source is None:
            self.trim_source = VideoFrames(path, self.widget.source_url, contain=True, precise=True)
        image, ready = self.trim_source.frame(stamp, False, 1, width, height)
        if not ready:
            return
        dimensions = self.display.osd_dimensions if self.display is not None else None
        signature = ('trim', stamp, id(image), frame.getRect(), str(dimensions))
        if signature != self.frame_signature:
            self.present_frame(image, signature, frame, dimensions)

    def draw(self, draft=None):
        if self.closed or self.project is None or self.error:
            return
        render = self.project['render']
        frame = self.editor.stage.frame()
        quality = getattr(self.editor, 'preview_quality', None)
        limit = quality.currentData() if quality is not None else 960
        # Keep the stage geometry and the audio clock intact when changing the render budget.
        scale = min(limit / max(render['width'], render['height']),
                    (frame.width() or 640) / render['width'], 1.)
        width = max(2, round(render['width'] * scale))
        height = max(2, round(render['height'] * scale))
        if self.trim is not None:
            self.draw_trim(frame, width, height)
            return
        stamp = min(self.position, max(0, duration(self.project)-.00001))
        playing = self.want_play and not self.preparing
        clips = placed_clips(self.project)
        main = next((row for row in clips if row[1] <= stamp < row[2]), None)
        active, video_images, ready = set(), {}, True
        main_image = None
        if main:
            clip, start, _ = main
            key = self.main_source_keys[clip['id']]
            active.add(key)
            main_image, valid = self.source_frame(key, self.project['media'][clip['source']],
                clip['start']+(stamp-start)*clip['speed'], clip['speed'], width, height, contain=True, playing=playing)
            ready &= valid
            index = clips.index(main)+1
            if index < len(clips) and self.main_source_keys[clips[index][0]['id']] != key:
                following = clips[index][0]
                key = self.main_source_keys[following['id']]
                active.add(key)
                self.source_frame(key, self.project['media'][following['source']], following['start'], following['speed'], width, height, contain=True)
        visuals, image_layout = [], []
        layers = enabled_layers(self.project, draft)
        transitions = transition_map(layers) if draft and draft['kind'] == 'video' else self.transitions
        for item, start, stop in sorted(layers, key=lambda row: row[0]['track']):
            if item['kind'] == 'audio' or not start <= stamp < stop:
                continue
            visuals.append((item, start, stop))
            if item['kind'] == 'image':
                # Moving a still along a track affects this frame only when its
                # visibility or stacking changes. Canvas edits also change these fields.
                motion = item.get('sticker_motion')
                phase = stamp - start + item.get('in', 0) if motion else None
                image_layout.append((len(visuals), item['id'], item['source'], item['x'], item['y'],
                                     item['w'], item['h'], item.get('rotation', 0), item['opacity'],
                                     item.get('flip', False), motion, phase))
            elif item['kind'] == 'video':
                key = self.layer_source_keys[item['id']]
                active.add(key)
                image, valid = self.source_frame(key, self.project['media'][item['source']],
                    item['in']+(stamp-start)*item['speed'], item['speed'],
                    max(2, round(item['w']*width)), max(2, round(item['h']*height)),
                    contain=item.get('contain', False), playing=playing)
                video_images[item['id']] = image
                ready &= valid
                following = self.following_video.get(item['id'])
                if following:
                    key = self.layer_source_keys[following['id']]
                    active.add(key)
                    self.source_frame(key, self.project['media'][following['source']], following['in'], following['speed'],
                        max(2, round(following['w']*width)), max(2, round(following['h']*height)),
                        contain=following.get('contain', False))
        for key in set(self.sources)-active:
            self.sources.pop(key).close()
        self.frame_ready = bool(ready)
        dimensions = self.display.osd_dimensions if self.display is not None else None
        display_ready = bool(dimensions and dimensions.get('w') and dimensions.get('h'))
        other_draft = str(draft) if draft and draft['kind'] != 'image' else None
        signature = (self.generation, stamp, width, height, frame.getRect(), display_ready, tuple(image_layout), other_draft, id(main_image),
                     tuple((key, id(image)) for key, image in video_images.items()))
        if signature == self.frame_signature:
            return
        image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.black)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        try:
            if main_image is not None:
                painter.drawImage(0, 0, main_image)
            if main and self.project.get('danmaku'):
                clip, start, _ = main
                info = self.project['media'][clip['source']]
                if info.get('danmaku_path') and not info.get('chat_burned'):
                    key = (clip['id'], width, height)
                    if key not in self.scenes:
                        self.scenes[key] = ChatScene(load_events(info), width, height, info.get('chat_size',36), info.get('chat_opacity',80))
                    painter.drawImage(0, 0, self.scenes[key].frame_at(clip['start']+(stamp-start)*clip['speed']-info.get('danmaku_offset',0)))
            for graphics, rows in groupby(visuals, key=lambda row: row[0]['kind'] != 'video'):
                rows = list(rows)
                if graphics:
                    layer = ProjectGraphics(self.project, width, height, rows)
                    layer.images = self.images
                    painter.drawImage(0, 0, layer.frame_at(stamp))
                else:
                    for item, start, _ in rows:
                        video = video_images[item['id']]
                        if video is None:
                            continue
                        painter.save()
                        painter.setOpacity(item['opacity'])
                        w, h = item['w']*width, item['h']*height
                        painter.translate((item['x']+item['w']/2)*width, (item['y']+item['h']/2)*height)
                        painter.rotate(item.get('rotation',0))
                        bounds = QRectF(-w/2, -h/2, w, h)
                        chat = None
                        if self.project.get('free_tracks') and self.project.get('danmaku'):
                            info = self.project['media'][item['source']]
                            if info.get('danmaku_path') and not info.get('chat_burned'):
                                key = (item['id'], video.width(), video.height())
                                if key not in self.scenes:
                                    self.scenes[key] = ChatScene(load_events(info), video.width(), video.height(),
                                                                info.get('chat_size', 36), info.get('chat_opacity', 80))
                                source_time = item['in'] + (stamp-start)*item['speed']
                                chat = self.scenes[key].frame_at(source_time-info.get('danmaku_offset', 0))
                        painter.drawImage(bounds, effect_frame(video, item, stamp-start, transitions, chat))
                        painter.restore()
            if self.project.get('subtitles'):
                painter.drawImage(0, 0, SubtitleGraphics(self.project, width, height).frame_at(stamp))
        finally:
            painter.end()
        self.present_frame(image, signature, frame, dimensions)

    def present_frame(self, image, signature, frame, dimensions):
        self.last_frame, self.frame_signature = image, signature
        if dimensions and dimensions.get('w') and dimensions.get('h'):
            viewport = QRectF(0, 0, dimensions['w'], dimensions['h'])
            target = frame
            if not viewport.contains(frame):
                visible = frame.intersected(viewport).toAlignedRect()
                picture = QImage(visible.size(), QImage.Format_ARGB32_Premultiplied)
                picture.fill(Qt.black)
                painter = QPainter(picture)
                painter.setRenderHint(QPainter.SmoothPixmapTransform)
                painter.drawImage(frame.translated(-visible.left(), -visible.top()), image)
                painter.end()
                image, target = picture, QRectF(visible)
            buffer = ctypes.create_string_buffer(image.constBits().tobytes())
            self.display.command('overlay-add', 61, round(target.left()), round(target.top()),
                '&'+str(ctypes.addressof(buffer)), 0, 'bgra', image.width(), image.height(), image.bytesPerLine(),
                round(target.width()), round(target.height()))
            self.buffer = buffer

    def tick(self):
        if self.closed or self.project is None or self.error:
            return
        if self.trim is not None:
            try:
                self.draw()
            except Exception as error:
                logger.exception('DDCut preview failed stage=trim position=%.3f', self.position)
                self.set_trim(None)
                self.editor.show_status('裁剪预览失败：' + str(error))
            return
        stage = 'scrub'
        try:
            if self.editor.timeline.scrubbing:
                # Coalesce mouse moves on the preview timer. Rebuild the mixed
                # audio stream only after the ruler releases its final target.
                self.draw()
                return
            stage = 'audio'
            if self.pending_seek is not None and (self.want_play or time.monotonic()-self.seek_changed >= .08):
                if self.clock:
                    old, self.clock = self.clock, None
                    old.close()
                self.clock = AudioClock(self.editor.workspace.service.options()['ffmpeg'], self.project,
                    min(self.pending_seek,max(0,duration(self.project)-.001)), self.editor.hub.root/'work',self.muted)
                self.clock.core.speed = self.rate
                self.clock.core.volume = self.volume
                self.pending_seek = None
            if self.clock:
                error = self.clock.error()
                if error:
                    raise RuntimeError(error)
                if self.clock.core.eof_reached and self.want_play:
                    self.stamp, self.want_play, self.ended = duration(self.project), False, True
                    self.clock.core.pause = True
            stage = 'frame'
            self.draw(self.editor.stage.drag['draft'] if self.editor.stage.drag else getattr(self.editor, 'inspector_draft', None))
            displayed = self.display is None or self.display.current_vo == 'null' or self.buffer is not None
            if self.preparing and self.clock and self.clock.ready and self.pending_seek is None and self.frame_ready and displayed:
                self.preparing, self.ready = False, True
            if self.clock:
                self.clock.core.pause = not (self.want_play and self.ready)
            if self.recovering and self.ready:
                self.recovering = False
                self.last_recovery = time.monotonic()
                logger.info('DDCut preview recovered position=%.3f playing=%s', self.position, self.want_play)
        except Exception as error:
            self.fail(error, stage)

    def retry_preview(self):
        if self.closed or not self.error:
            return
        if self.editor.timeline.scrubbing:
            self.retry_timer.start()
            return
        self.editor.request_preview()

    def fail(self, error, stage):
        # A single good frame between failures must not start a restart loop.
        stable = self.last_recovery is None or time.monotonic() - self.last_recovery >= 2
        retry = stable and not self.recovering and not isinstance(error, (FileNotFoundError, PermissionError))
        self.timer.stop()
        self.retry_timer.stop()
        self.error, self.ready = str(error) or type(error).__name__, False
        try:
            self.pending_seek = self.position
            if self.clock:
                self.clock.core.pause = True
        except Exception:
            logger.exception('DDCut preview failed to pause audio')
            if self.pending_seek is None:
                self.pending_seek = self.stamp
            old, self.clock = self.clock, None
            old.close()
        logger.error('DDCut preview failed stage=%s position=%.3f scrubbing=%s playing=%s retry=%s',
                     stage, self.pending_seek, self.editor.timeline.scrubbing, self.want_play, retry,
                     exc_info=error)
        self.recovering = retry
        if retry:
            self.retry_timer.start()
        else:
            self.want_play = False

    def update_captions(self, data):
        if self.project is None:
            return
        for name in ('subtitles', 'subtitle_style'):
            if name in data:
                self.project[name] = deepcopy(data[name])
            else:
                self.project.pop(name, None)
        self.frame_signature = None
        self.refresh_frame(self.editor.inspector_draft)

    def refresh_frame(self, draft=None):
        if self.trim is not None:
            return
        try:
            self.draw(draft)
        except Exception as error:
            self.fail(error, 'refresh')

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.retry_timer.stop()
        self.timer.stop()
        self.set_trim(None)
        if self.display is not None:
            self.display.overlay_remove(61)
        for source in self.sources.values():
            source.close()
        self.sources.clear()
        if self.clock:
            self.stamp = self.clock.position
            self.clock.close()
            self.clock = None
        self.buffer = None
        self.images.clear()
        self.scenes.clear()
        self.last_frame, self.project = None, None
        self.ready, self.want_play = False, False
