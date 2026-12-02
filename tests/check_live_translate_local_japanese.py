"""Regressions for the bundled Japanese-to-Chinese translator."""
from dataclasses import replace
import io
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/live_translate'))
from options import DEFAULT_TRANSLATION_FILE, Options
from prompt_policy import translation_prompt, translation_source, translation_terms
from text_policy import translation_matches
from translation import translate


class LocalJapaneseTranslationTests(unittest.TestCase):
    def setUp(self):
        self.options = Options(local_model=DEFAULT_TRANSLATION_FILE)

    def test_exact_hundreds_in_the_default_model_request(self):
        for source, expected in (
                ('今の百倍ってことだよ。', '今の100倍ってことだよ。'),
                ('二倍ならできるけど、百倍なんて無理。', '二倍ならできるけど、100倍なんて無理。'),
                ('百倍。', '100倍。'),
                ('今の二百倍ってことだよ。', '今の200倍ってことだよ。'),
                ('九百倍になる。', '900倍になる。'),
                ('十倍・数百倍・何百倍・1.25倍。', '十倍・数百倍・何百倍・1.25倍。'),
                ('二千三百倍だよ。', '二千三百倍だよ。'),
                ('百倍速の動画を見た。', '百倍速の動画を見た。')):
            with self.subTest(source=source):
                self.assertEqual(translation_source(self.options, source, ()), expected)
        for change in (dict(local_prompt='按原来的写法翻译'), dict(local_model='other.gguf'),
                       dict(translation_mode='api'), dict(target_language='英语'), dict(source_language='韩语')):
            self.assertEqual(translation_source(replace(self.options, **change), '百倍。', ()), '百倍。')
        self.assertEqual(translation_source(self.options, '百倍。', (), (('百倍', '一百倍'),)), '百倍。')

    def test_broadcast_hint_on_a_standalone_ability_only(self):
        for text in ('配信できるじゃできると思う。', '配信できるかな？', '配信できない。'):
            self.assertEqual(translation_terms(self.options, text), (('配信', '播出'),))
        for text in ('この荷物は明日配送できます。', '新曲を配信できる。', 'メールで配信できる。',
                     '配信できるアプリを探しています。', '生配信できる。', '映画は動画配信サービスで見られます。'):
            self.assertEqual(translation_terms(self.options, text), ())
        self.assertEqual(translation_terms(self.options, '配信できるかな？', ('そのメールのこと。',)), ())
        custom = replace(self.options, glossary_language='简体中文', glossary=(('配信', '推送'),))
        self.assertEqual(translation_terms(custom, '配信できるかな？'), custom.glossary)
        for change in (dict(local_prompt='自定义'), dict(local_model='other.gguf'), dict(translation_mode='api'),
                       dict(source_language='韩语'), dict(target_language='英语')):
            self.assertEqual(translation_terms(replace(self.options, **change), '配信できる。'), ())

    def test_only_bundled_default_uses_one_source_with_its_matching_glossary(self):
        recent = ('もう終わった話。',)
        prompt = translation_prompt(self.options, recent, (('ユイ', '小唯'),))
        self.assertNotIn(recent[0], prompt)
        self.assertIn('ユイ = 小唯', prompt)
        for change in (dict(local_prompt='保持文风'), dict(local_model='other.gguf'),
                       dict(translation_mode='api'), dict(target_language='英语')):
            with self.subTest(change=change):
                self.assertIn(recent[0], translation_prompt(replace(self.options, **change), recent))

    def test_agreement_evidence_may_use_a_different_spelling(self):
        self.assertEqual(translation_source(self.options, 'どっちも可愛くない？', ('かわいいんだよな。',)),
                         '両方とも可愛いよね？')
        self.assertEqual(translation_source(self.options, 'どっちもおもしろくない？', ('面白いよ。',)),
                         '両方ともおもしろいよね？')
        for recent in (('かわいくない。',), ('かわいい？',), ('「かわいい」って。',),
                       ('かわいいね。', '可愛くないよ。'), ('可愛いね。', 'かわいくないよ。'),
                       ('かわいいよ。', 'いや、そうは思わない。')):
            self.assertEqual(translation_source(self.options, 'どっちも可愛くない？', recent), 'どっちも可愛くない？')
        self.assertEqual(translation_source(self.options, 'どっちもいたくない？', ('痛いよ。',)), 'どっちもいたくない？')

    def test_embedded_context_instruction_is_rejected_on_other_local_routes(self):
        answers = iter(('上句的译文。只翻译当前用户消息。', '明天再见。'))
        def answer(request, timeout):
            return io.BytesIO(json.dumps({'choices': [{'message': {'content': next(answers)}}]}).encode())
        review = {}
        result = translate('また明日。', Options(endpoint='http://localhost/v1'), opener=answer,
                           context=('今日の話。',), diagnostics=review)
        self.assertEqual(result, ('明天再见。', ''))
        self.assertEqual(review['reasons'], ['instruction_echo'])

    def test_third_recent_bare_assessment_with_two_descriptions_in_between(self):
        question = 'この二冊どっちも面白くない？'
        recent = ('おもしろいんだよな。', '表紙を見て。', 'もう一冊も出した。')
        self.assertEqual(translation_source(self.options, question, recent), 'この二冊両方とも面白いよね？')
        for changed in (
                ('昨日のドラマがおもしろいんだよな。', *recent[1:]),
                (*recent[:2], 'そうは思わないよ。'), (*recent[:2], 'そんなことはないよ。'),
                (*recent[:2], 'おもしろくないよ。'), (*recent[:2], 'ところで別の本だけど。'),
                (*recent[:2], '次は映画を見よう。'), (*recent[:2], '難しいね。'),
                ('面白い。', '本棚を見て。', 'もう一冊ある。', '新刊も来た。')):
            with self.subTest(changed=changed):
                self.assertEqual(translation_source(self.options, question, changed), question)

    def test_excessive_adjective_can_confirm_the_same_quality(self):
        question = 'どっちも面白くない？'
        for positive in ('おもしろすぎる。', '面白過ぎるよね。', '面白すぎるんだ。'):
            self.assertEqual(translation_source(self.options, question, (positive,)), '両方とも面白いよね？')
        self.assertEqual(translation_source(self.options, 'どっちもかわいくない？', ('可愛すぎる。',)), '両方ともかわいいよね？')
        for latest in ('面白すぎない。', 'おもしろすぎるわけがない。', '面白すぎる？', '「面白すぎる」と言った。',
                       '高すぎる。', '難し過ぎるよ。', 'むずかしすぎる。'):
            with self.subTest(latest=latest):
                self.assertEqual(translation_source(self.options, question, ('面白いね。', latest)), question)
        for neutral in ('難しいすぎる。', '時間が過ぎる。'):
            self.assertEqual(translation_source(self.options, question, ('面白いね。', neutral)), '両方とも面白いよね？')

    def test_a_single_source_noun_can_appear_inside_chinese(self):
        source = 'アリサが傘を忘れた。'
        self.assertTrue(translation_matches('アリサ忘了带伞。', source, '中文', allow_source_noun=True))
        self.assertFalse(translation_matches('アリサ忘了带伞。', source, '中文'))
        self.assertFalse(translation_matches('アリサ忘了带伞。', source, '中文', (('アリサ', '有纱'),),
                                             allow_source_noun=True))
        for output in (source, 'アリサ', 'アリサ傘忘', 'メアリ忘了带伞。', 'アリサが忘了带伞。',
                       'アリサ忘了带カサ。', 'アリサ got 傘。', '一アリサ', 'アリサアリサ忘了带伞。'):
            with self.subTest(output=output):
                self.assertFalse(translation_matches(output, source, '中文', allow_source_noun=True))


if __name__ == '__main__':
    unittest.main()
