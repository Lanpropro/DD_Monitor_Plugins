"""Per-session draft/final ordering, independent from the caption surface."""


class CaptionProgress:
    def __init__(self):
        self.reset()

    def reset(self):
        self.sequence = (0, 0)
        self.final_segment = 0
        self.visible_final = None
        self.translated = ''

    def accept(self, result, *, original_only=False):
        phase = result.get('phase', 'final')
        segment = result.get('segment_id', 0)
        sequence = (segment, result.get('revision', 0))
        if result.get('event') == 'translation':
            if sequence != self.visible_final:
                return None
            self.translated = result['translated']
            return (result['text'], self.translated) if self.translated else ()
        if segment and (sequence <= self.sequence or phase == 'draft' and segment <= self.final_segment):
            return None
        self.sequence = sequence
        if phase == 'draft':
            if self.visible_final is not None and not original_only:
                return ()
            return result['text'] + ' …', ''
        self.final_segment = segment
        if result.get('event') == 'quality_review':
            return ()
        self.visible_final = sequence
        self.translated = result.get('translated', '')
        return result['text'], self.translated
