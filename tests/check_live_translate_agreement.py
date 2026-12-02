"""Conservative local rendering of Japanese requests for agreement."""
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/live_translate'))
from options import Options
from prompt_policy import translation_source
from translation import translate


class AgreementTranslationTests(unittest.TestCase):
    def setUp(self):
        self.options = Options(endpoint='http://localhost/v1')
        self.question = 'この箱はどっちも大きくない？'
        self.evidence = ('これ大きいんだよな。',)

    def test_same_positive_predicate_and_collective_scope(self):
        for source in ('この箱はどっちも大きくない？', 'この箱はどちらも大きくない?', 'この箱は両方とも大きくない？'):
            with self.subTest(source=source):
                self.assertEqual(translation_source(self.options, source, self.evidence), 'この箱は両方とも大きいよね？')

    def test_absent_stale_or_contradictory_context_leaves_source_intact(self):
        for recent in ((), ('黒いよ。',), ('大きいよ。', '赤いね。', '黒いね。'),
                       ('大きいよ。', '大きくない。'), ('大きいよ。', 'そうは思わない。'),
                       ('大きいかも。',), ('大きい？',), ('「大きい」と言った。',)):
            with self.subTest(recent=recent):
                self.assertEqual(translation_source(self.options, self.question, recent), self.question)

    def test_question_strength_forms_and_negation(self):
        for text, evidence in (
                ('どっちも大きくない。', self.evidence), ('どっちも全然大きくない？', self.evidence),
                ('「どっちも大きくない？」', self.evidence), ('いや、どちらも大きくない？', self.evidence),
                ('傷は痛くない？', ('痛いね。',)), ('どっちも買いたくない？', ('買いたい。',)),
                ('どっちも使えなくない？', ('使えない。',)), ('どっちも安くないの？', ('安いよ。',)),
                ('どっちも閉めてくれない？', ('大きい。',)), ('窓を閉めてくれない？', self.evidence)):
            with self.subTest(text=text):
                self.assertEqual(translation_source(self.options, text, evidence), text)

    def test_other_routes_and_custom_prompt_use_exact_source(self):
        for changes in (dict(translation_mode='api'), dict(source_language='韩语'), dict(target_language='英语'),
                        dict(local_prompt='保留日文原句结构')):
            with self.subTest(changes=changes):
                self.assertEqual(translation_source(replace(self.options, **changes), self.question, self.evidence),
                                 self.question)

    def test_evidence_is_local_only_and_final_still_runs_quality_checks(self):
        requests = []
        answers = iter(('これは日本語です。', '这两个箱子都大吗？'))

        def open_completion(request, timeout):
            requests.append(json.loads(request.data))
            return BytesIO(json.dumps({'choices': [{'message': {'content': next(answers)}}]}).encode())

        review = {}
        result = translate(self.question, self.options, opener=open_completion, on_partial=lambda _: None,
                           question_evidence=self.evidence, diagnostics=review)
        self.assertEqual(result, ('这两个箱子都大吗？', ''))
        self.assertEqual(review, dict(attempts=2, reasons=['wrong_language']))
        for request in requests:
            self.assertTrue(request['stream'])
            self.assertEqual(request['messages'][1]['content'], 'この箱は両方とも大きいよね？')
            self.assertNotIn(self.evidence[0], request['messages'][0]['content'])


if __name__ == '__main__':
    unittest.main()
