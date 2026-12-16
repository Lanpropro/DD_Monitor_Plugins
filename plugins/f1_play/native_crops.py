"""Feed the shared floating crop UI with frames from the native IPTV player."""
from concurrent.futures import CancelledError
from importlib import import_module
from time import monotonic

from PySide6.QtGui import QImage


class NativeCrops:
    def __init__(self, match):
        self.match = match
        package = type(match).__module__.rsplit('.', 1)[0]
        self.floating = import_module(f'{package}.floating_control')
        self.choose_existing_crop = match.choose_crop
        self.apply_stock_quality = match._apply_crop_quality
        self.stock_crop_policy = match._crop_source_policy
        self.update_native_controls = match._native_controls
        self.release_native = match.native_picture.release
        panel = match.comparison_panel
        self.stock_rooms = panel.rooms_to_show
        self.stock_comparison = panel.render
        self.stock_heading = panel.heading_label.setText
        panel.rooms_to_show = self.comparison_rooms
        panel.render = self.render_comparison
        panel.heading_label.setText = self.set_comparison_heading
        self.alignment = self.preview = self.capture_ticket = None
        self.region_frame = None
        self.show_region = False
        self.source = self.pending = self.selection = None
        self.next_frame = 0.
        match.choose_crop = self.choose_crop
        match._apply_crop_quality = self.apply_crop_quality
        match._crop_source_policy = self.crop_source_policy
        match._native_controls = self.update_controls
        match.native_picture.release = self.release

    def close(self):
        del self.match.choose_crop
        del self.match._apply_crop_quality
        del self.match._crop_source_policy
        del self.match._native_controls
        del self.match.native_picture.release
        del self.match.comparison_panel.rooms_to_show
        del self.match.comparison_panel.render
        del self.match.comparison_panel.heading_label.setText
        self.reset(None)

    def crop_source_policy(self, row):
        if (row.platform is not None and row.platform.kind == 'qie'
                and (len(row.quality_options) < 2 or self.crop_tier(row) is None)):
            # A single official rendition cannot be downgraded. Reopening it
            # when a crop is applied only drops the continuous sync history.
            return 'source'
        return self.stock_crop_policy(row)

    def apply_crop_quality(self):
        match = self.match
        if match.running and match.native_main is not None:
            for row in match.rows.values():
                seed = getattr(row.decoder, 'seed', None)
                if not seed or not row.actual_quality:
                    continue
                policy = match._crop_source_policy(row)
                if seed.get('crop_quality_policy', 'source') == policy:
                    continue
                balanced = policy == 'balanced'
                tier = self.crop_tier(row) if balanced else row.quality
                if tier == row.actual_quality:
                    # Reuse the live connection, including an originally higher
                    # request that the platform served at 720p. A later reconnect
                    # must still apply the policy selected for the current layout.
                    seed.update(crop_quality_policy=policy, balanced_quality=balanced,
                                highest_quality=row.quality_auto and row is match.native_main,
                                quality=tier)
        self.apply_stock_quality()

    @staticmethod
    def crop_tier(row):
        options = row.quality_options
        if not options and row.platform is None:
            from ddm.bili import QUALITY_CHOICES
            options = [{'desc': name, 'qn': qn} for name, qn in QUALITY_CHOICES]
        return next((item['qn'] for item in options if '720' in str(item.get('desc', ''))), None)

    def release(self):
        self.reset(None)
        self.release_native()

    def update_controls(self, selected):
        self.update_native_controls(selected)
        if selected is not None:
            selected.floating_button.setEnabled(True)
        self.sync_source()

    def reset(self, source):
        previous = self.source
        self.source = source
        self.pending = self.selection = None
        self.capture_ticket = self.region_frame = None
        self.show_region = bool(source and tuple(source[0].crop) != (0, 0, 1, 1))
        self.next_frame = 0.
        if previous is not None:
            row = previous[0]
            if row.crop_editor is not None:
                row.crop_editor.reject()
            if row.region_editor is not None:
                row.region_editor.reject()
            card = self.match.comparison_panel.cards.get(row.room_id)
            if card is not None:
                card[2].set_frame(None)
            for crop in self.match.floating_crops.get(row.room_id, {}).values():
                crop.set_frame(None)

    def sync_source(self):
        native = self.match.native_picture
        row = self.match.native_main
        source = None
        if self.match.running and row is not None and native.row is row and native.player is not None:
            source = row, native.player, native.epoch
        if source != self.source:
            self.reset(source)
        return source

    def choose_crop(self, row, floating=False, *, current=None):
        if row is not self.match.native_main:
            return self.choose_existing_crop(row, floating, current=current)
        if (row.crop_editor if floating else row.region_editor) is not None:
            return self.floating.choose_crop(self.match, row, floating, current=current)
        if self.sync_source() is None:
            self.match.context.notify('请等 IPTV 主画面出画后再框选')
            return
        self.selection = floating, current, monotonic() + 2.
        self.render()

    def comparison_rooms(self):
        rooms = self.stock_rooms()
        if self.source is not None and self.source[0] is self.match.native_main and self.show_region:
            return (self.source[0].room_id, *rooms)
        return rooms

    def set_comparison_heading(self, text):
        if text == '偏移对照 · 解说画面' and self.show_region and self.source and self.source[0] is self.match.native_main:
            text = '偏移对照 · 主画面与解说画面'
        self.stock_heading(text)

    def render_comparison(self, clock, shifts):
        row = self.match.native_main
        if row is None or self.source is None or self.source[0] is not row or not self.show_region:
            return self.stock_comparison(clock, shifts)
        # The stock reference card mirrors the main canvas. Feed only that
        # render pass and keep libmpv's separately observed position intact.
        canvas = self.match.canvas
        previous, waiting, position = canvas.frame, canvas.waiting, row.actual_position
        canvas.frame, canvas.waiting = self.region_frame, self.region_frame is None
        try:
            self.stock_comparison(clock, shifts)
        finally:
            canvas.frame, canvas.waiting, row.actual_position = previous, waiting, position
        panel = self.match.comparison_panel
        if row.paused and row.room_id in panel.shown_rooms:
            card = panel.cards[row.room_id][2]
            card.waiting = self.region_frame is None
            card.set_frame(self.region_frame)

    def render(self):
        source = self.sync_source()
        if source is None:
            return
        row, player, _epoch = source
        crops = self.match.floating_crops.get(row.room_id, {})
        now = monotonic()
        if self.selection is not None and now >= self.selection[2]:
            self.selection = None
            self.match.context.notify('未取得 IPTV 主画面，请在画面恢复后重试框选')
        show = self.show_region and self.match.compare.isChecked()
        if self.pending is not None and self.pending.done():
            pending, self.pending = self.pending, None
            ticket, self.capture_ticket = self.capture_ticket, None
            if self.selection is not None or ((show or crops) and not row.paused) or ticket is not None:
                try:
                    image = self.to_image(pending.result())
                except (CancelledError, RuntimeError, OSError, ValueError):
                    image = None
                if image is not None:
                    frame = now, image
                    if ticket is not None:
                        low, origin, for_alignment, for_preview = ticket
                        high, _ = player.playback_timing()
                        if for_alignment and self.alignment is not None:
                            self.alignment.push_frame(source, low, high, origin, image)
                        if for_preview and self.preview is not None:
                            self.preview.push_frame(source, low, high, origin, image)
                    if not row.paused:
                        for crop in crops.values():
                            crop.set_frame(frame)
                        if show:
                            self.region_frame = frame
                    if self.selection is not None:
                        self.open_editor(row, frame)
        if self.pending is None and now >= self.next_frame:
            align = self.alignment is not None and self.alignment.wants_frame(source, now)
            preview = self.preview is not None and self.preview.wants_frame(source, now)
            if self.selection is None and not ((show or crops) and not row.paused) and not (align or preview):
                return
            # Comparison alone is a small preview. Reuse the 30 Hz floating
            # capture only while a playing crop actually needs it.
            self.next_frame = now + (1 / 30 if crops and not row.paused else 1 / 15 if align else .1)
            if align or preview:
                low, _ = player.playback_timing()
                self.capture_ticket = low, self.match.native_picture.origin, align, preview
            self.pending = player.request_video_frame()
            if self.pending is None:
                self.capture_ticket = None

    def open_editor(self, row, frame):
        floating, slot, _deadline = self.selection
        self.selection = None
        # The shared editor freezes the main canvas frame when it opens.
        # Supply only this snapshot. libmpv still owns the displayed picture.
        canvas = self.match.canvas
        previous = canvas.frame
        canvas.frame = frame
        try:
            editor = self.floating.choose_crop(self.match, row, floating, current=slot)
        finally:
            canvas.frame = previous
        if not floating and editor is not None:
            source = self.source

            def accept_region():
                if source == self.source and self.match.rows.get(row.room_id) is row:
                    self.show_region = True
                    self.region_frame = frame

            editor.accepted.connect(accept_region)

    @staticmethod
    def to_image(result):
        if not result or result.get('format') != 'bgr0':
            return None
        width, height, stride, data = (result[key] for key in ('w', 'h', 'stride', 'data'))
        if width > 0 and height > 0 and stride >= width * 4 and len(data) >= height * stride:
            image = QImage(data, width, height, stride, QImage.Format_RGB32)
            # libmpv leaves the fourth byte undefined in bgr0 pixels.
            return image.convertToFormat(QImage.Format_RGB888)
        return None
