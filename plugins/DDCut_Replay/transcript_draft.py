"""In-flight captions stay out of the saved project and its undo stack."""
from queue import SimpleQueue

from .project import identity
from .subtitles import ASR_STYLE, anchor_cues


class TranscriptDraft:
    def __init__(self):
        self.incoming = SimpleQueue()
        self.rows = {}
        self.edits = {}

    def drain(self):
        if self.incoming.empty():
            return False
        while not self.incoming.empty():
            cue = self.incoming.get_nowait()
            key = cue['start'], cue['end']
            if key not in self.rows:
                self.rows[key] = dict(cue, id=identity(), draft=True)
            else:
                self.rows[key]['text'] = cue['text']
        return True

    def corrected(self, cue):
        edit = self.edits.get(cue['id'])
        if not edit:
            return cue
        original, text = edit
        # A translation may arrive after the user has already corrected the source line.
        if cue['text'].startswith(original + '\n') and '\n' not in text:
            text += cue['text'][len(original):]
        return dict(cue, text=text)

    def preview(self, data):
        view = dict(data)
        install_rows(view, [self.corrected(row) for row in self.rows.values()])
        return view


def apply_transcript(data, cues, draft=None):
    rows = []
    for cue in anchor_cues(data, cues):
        pending = draft and draft.rows.get((cue['start'], cue['end']))
        if pending:
            cue['id'] = pending['id']
            cue = draft.corrected(cue)
        if not draft or cue['id'] not in draft.edits:
            cue['origin'] = 'auto'
        rows.append(cue)
    return install_rows(data, rows)


def install_rows(data, rows):
    manual = [cue for cue in data.get('subtitles', []) if cue.get('origin') != 'auto']
    if manual:
        rows = [row for row in rows if not any(row['start'] < other['end'] and row['end'] > other['start']
                                               for other in manual)]
    if rows and not data.get('subtitle_style'):
        if manual:
            rows = [dict(row, style=dict(ASR_STYLE)) for row in rows]
        else:
            data['subtitle_style'] = dict(ASR_STYLE)
    data['subtitles'] = manual + rows
    return len(rows)
