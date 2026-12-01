"""Per-session draft/final ordering, independent from the caption surface."""


class CaptionProgress:
    def __init__(self):
        self.reset()

    def reset(self):
        self.sequence = (0, 0)
        self.final_segment = 0
        self.visible_final = None
        self.final_text = ''
        self.translated = ''
        self.translation_done = False
        self.draft_visible = False

    def _discard_draft(self):
        if self.draft_visible:
            self.draft_visible = False
            return self.final_text, self.translated
        return ()

    def accept(self, result, *, original_only=False):
        event = result.get('event')
        if event == 'audio_gap':
            return self._discard_draft()
        phase = result.get('phase', 'final')
        segment = result.get('segment_id', 0)
        sequence = (segment, result.get('revision', 0))
        if event in ('translation_partial', 'translation'):
            if sequence != self.visible_final or self.translation_done or self.draft_visible:
                return None
            self.translation_done = event == 'translation'
            translated = result['translated']
            if translated and not self.translation_done:
                translated += ' …'
            if translated == self.translated:
                return ()
            self.translated = translated
            return self.final_text, translated
        if segment and (sequence <= self.sequence or phase == 'draft' and segment <= self.final_segment):
            return None
        self.sequence = sequence
        if phase == 'draft':
            if self.visible_final is not None and not (original_only or self.translation_done):
                return ()
            self.draft_visible = True
            return result['text'] + ' …', ''
        self.final_segment = segment
        if event == 'quality_review':
            return self._discard_draft()
        self.draft_visible = False
        self.visible_final = sequence
        self.final_text = result['text']
        self.translated = result.get('translated', '')
        self.translation_done = bool(self.translated) or original_only
        return self.final_text, self.translated
