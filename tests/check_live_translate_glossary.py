"""Room/language term selection, prompt budgets and explicit-name validation."""
import io
import json
from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/live_translate'))
from glossary import parse_terms, room_terms, matched_terms
from options import DEFAULT_TRANSLATION_FILE, Options
from translation import translate
from text_policy import translation_matches
from prompt_policy import translation_prompt, translation_source, translation_terms


class HyKoreanRequestTests(unittest.TestCase):
    options = Options(endpoint='http://localhost/v1', source_language='韩语',
                      local_model='models/HY-MT1.5-1.8B-Q4_K_M.gguf')
    sampling = dict(temperature=.7, top_k=20, top_p=.6, repeat_penalty=1.05, seed=42, max_tokens=256)
    source = '바다가 예뻐요.'
    context = ('어제 이야기예요.',)
    instruction = '将以下文本翻译为中文，注意只需要输出翻译后的结果，不要额外解释：'
    retry = '必须改写为简体中文，不得返回原文或说明文字。只输出译文。只翻译当前句一次，不重复前文或续写。'

    def request(self, options, *answers, stream=False):
        self.requests, self.previews, self.review = [], [], {}
        replies = iter(answers)

        def opener(request, timeout):
            self.requests.append(json.loads(request.data))
            answer = next(replies)
            if stream:
                data = ''.join('data: ' + json.dumps({'choices': [{'delta': {'content': piece}}]}) + '\n\n'
                               for piece in answer)
                return io.BytesIO((data + 'data: [DONE]\n\n').encode())
            return io.BytesIO(json.dumps({'choices': [{'message': {'content': answer}}]}).encode())

        return translate(self.source, options, context=self.context, opener=opener, diagnostics=self.review,
                         on_partial=self.previews.append if stream else None)

    def test_single_user_request_uses_only_current_source_and_known_model_sampling(self):
        for options in (self.options, replace(self.options, local_model=self.options.local_model.lower(),
                                              target_language='中文', local_prompt='  ')):
            self.assertEqual(self.request(options, '大海很美。'), ('大海很美。', ''))
            message = dict(role='user', content=self.instruction + '\n\n' + self.source)
            self.assertEqual(self.requests, [dict(self.sampling, model=options.model, messages=[message], stream=False)])

    def test_stream_rejects_split_instruction_and_retries_with_only_matching_terms(self):
        options = replace(self.options, glossary_language='简体中文', glossary=(('바다', '大海'), ('산', '山')))
        echo = (self.instruction[:5], self.instruction[5:] + '大海很美。')
        self.assertEqual(self.request(options, echo, ('大海', '很美。'), stream=True), ('大海很美。', ''))
        self.assertEqual(self.previews, ['大海', '大海很美。'])
        self.assertEqual(self.review, dict(attempts=2, reasons=['instruction_echo']))
        first, second = self.requests
        prompt = '参考下面的翻译：\n바다 翻译成 大海\n\n' + self.instruction + '\n\n' + self.source
        self.assertEqual(first, dict(self.sampling, model=options.model, stream=True,
                                     messages=[dict(role='user', content=prompt)]))
        self.assertEqual(second, dict(first, messages=[dict(role='user', content=self.retry + '\n' + prompt)]))

    def test_echo_of_glossary_or_retry_rule_never_becomes_a_caption(self):
        options = replace(self.options, glossary_language='简体中文', glossary=(('바다', '大海'),))
        text, warning = self.request(options, ('바다 翻译成 大海',), (self.retry, '大海很美。'), stream=True)
        self.assertFalse(text)
        self.assertTrue(warning)
        self.assertEqual(self.previews, [])
        self.assertEqual(self.review, dict(attempts=2, reasons=['instruction_echo', 'instruction_echo']))

    def test_other_profiles_keep_their_two_messages_and_sampling(self):
        for change in (dict(local_model=DEFAULT_TRANSLATION_FILE), dict(local_model='HY-MT1.5-1.8B-Q8_0.gguf'),
                       dict(local_prompt='自选风格'), dict(translation_mode='api'), dict(source_language='日语'),
                       dict(translation_mode='api', api_prompt='自选风格'),
                       dict(target_language='繁体中文'), dict(target_language='英语')):
            with self.subTest(change=change):
                options = replace(self.options, **change)
                answer = 'Beautiful sea.' if options.target_language == '英语' else '大海很美。'
                self.assertEqual(self.request(options, answer), (answer, ''))
                prompt = translation_prompt(options, self.context, source=self.source)
                expected = dict(model=options.model, temperature=0, max_tokens=256, stream=False,
                                messages=[dict(role='system', content=prompt), dict(role='user', content=self.source)])
                if options.translation_mode == 'local':
                    expected['chat_template_kwargs'] = {'enable_thinking': False}
                self.assertEqual(self.requests, [expected])


class KoreanAcronymTests(unittest.TestCase):
    def test_only_one_verbatim_source_acronym_in_chinese_prose(self):
        source = 'USB를 다시 연결해 주세요.'
        def matches(text, original=source):
            return translation_matches(text, original, '简体中文', allow_source_acronym=True)

        self.assertTrue(matches('请重新连接USB。'))
        self.assertTrue(matches('请问你的MBTI是什么？', 'MBTI가 뭐예요?'))
        for text in ('USB', '请USB', '请重新连接CPU。', '请重新连接USB3。', '请重新连接usb。',
                     '请重新连接USB please。', '请重新连接USB和USB。', 'USB를 다시 연결해 주세요.', '请连接USB를。'):
            self.assertFalse(matches(text), text)
        for original in ('XUSB를 연결해요.', 'USB2를 연결해요.', 'Use USB please.', 'usb를 연결해요.'):
            self.assertFalse(matches('请重新连接USB。', original))
        self.assertFalse(translation_matches('请重新连接USB。', source, '简体中文'))

    def test_acronym_stream_is_limited_to_the_bundled_korean_default(self):
        opts = Options(endpoint='http://localhost/v1', local_model=DEFAULT_TRANSLATION_FILE,
                       source_language='韩语')
        def opener(request, timeout):
            pieces = ('请重新连接', 'US', 'B', '。')
            data = ''.join('data: ' + json.dumps({'choices': [{'delta': {'content': part}}]}) + '\n\n'
                           for part in pieces)
            return io.BytesIO((data + 'data: [DONE]\n\n').encode())

        for change in ({}, dict(local_prompt='只翻译'), dict(translation_mode='api'),
                       dict(source_language='日语'), dict(local_model='other.gguf')):
            previews, review = [], {}
            result, warning = translate('USB를 다시 연결해 주세요.', replace(opts, **change),
                                        opener=opener, diagnostics=review, on_partial=previews.append)
            self.assertNotIn('请重新连接US', previews)
            if change:
                self.assertEqual(result, '')
                self.assertTrue(warning)
                self.assertNotIn('请重新连接USB。', previews)
            else:
                self.assertEqual(result, '请重新连接USB。')
                self.assertEqual(review['attempts'], 1)
                self.assertIn(result, previews)


class GlossaryTests(unittest.TestCase):
    def test_korean_lists_require_distinct_titles_and_respect_user_vocabulary(self):
        options = Options(local_model=DEFAULT_TRANSLATION_FILE, source_language='韩语')
        source = '원신도 해보고 명조도 해보고 스타레일 스타레일도.'
        self.assertEqual(translation_source(options, source, ()),
                         '原神도 해보고 鸣潮도 해보고 星穹铁道 星穹铁道도.')
        self.assertEqual(translation_source(replace(options, target_language='繁体中文'), '명조와 원신', ()),
                         '鳴潮와 原神')
        for unrelated in ('명조와 명조', '원신청자는 명조를', '원신에서 쓰는 명조 글꼴', '명조 왕조와 원신'):
            self.assertEqual(translation_source(options, unrelated, ()), unrelated)
        glossary = (('명조', '手工术语'),)
        custom = replace(options, glossary=glossary, glossary_language='简体中文')
        self.assertEqual(translation_terms(custom, source), glossary)
        self.assertEqual(translation_source(custom, source, (), glossary), source)
        self.assertEqual(translation_source(replace(custom, glossary_language='繁体中文'), source, ()),
                         translation_source(options, source, ()))

    def test_live_korean_corrections_and_hesitations_have_narrow_boundaries(self):
        options = Options(local_model=DEFAULT_TRANSLATION_FILE, source_language='韩语')
        correction = '잠깐 아니 네가 할 것이 아니라니까.'
        self.assertEqual(translation_terms(options, correction), (('것이 아니라니까', '不应该'),))
        self.assertEqual(translation_source(options, correction, ()), '잠깐. 아니, 네가 할 것이 아니라니까.')
        repeated = '음, 음, 음, 저도 많이 많이 많이 좋아해요.'
        self.assertEqual(translation_source(options, repeated, ()), '음, 저도 많이 많이 좋아해요.')
        self.assertEqual(translation_source(options, '네, 어, 어, 어, 이제 다음입니다.', ()), '네, 이제 다음입니다.')
        self.assertEqual(translation_source(options, '좋아요. 자 다음 문제입니다.', ()), '좋아요.\n자 다음 문제입니다.')
        farewell = '다음에 봐요. 자 여러분, 저 갑니다.'
        self.assertEqual(translation_source(options, farewell, (), translation_terms(options, farewell)), farewell)
        for text in ('아니 내 것이 아니라니까.', '너가 할 것이 아니라니까?', '아니 네가 할 것이 맞아요.',
                     '정말 정말 정말 좋아해요.', '음, 음, 네.', '이건 내 마음이야.'):
            self.assertEqual(translation_terms(options, text), ())
            self.assertEqual(translation_source(options, text, ()), text)

    def test_korean_spoken_phrases_require_their_grammatical_context(self):
        options = Options(local_model=DEFAULT_TRANSLATION_FILE, source_language='韩语')
        for source, expected in [('여러분, 저 갑니다.', '我要走了'), ('자 인사해. 안녕하세요.', '打个招呼'),
                                 ('그쵸, 그쵸?', '对吧'), ('내 말 알겠냐?', '听懂了吗')]:
            self.assertEqual(translation_terms(options, source)[0][1], expected)
        for unrelated in ('여러분, 먼저 갑니다.', '저 갑니다.', '인사해 주세요.', '그쵸.', '알겠냐고 물어봤어요.'):
            self.assertEqual(translation_terms(options, unrelated), ())
        self.assertEqual(translation_source(options, '사과는 일본어로 뭐라고 해요?', ()),
                         '사과. 일본어로 뭐라고 해요?')
        self.assertEqual(translation_source(options, '다들 정말 감사해요.', ()), '다들, 정말 감사해요.')
        for source in ('여러분 모두 감사합니다.', '다들 정말 잘했어요.', '영어로 뭐라 하나요?'):
            self.assertEqual(translation_source(options, source, ()), source)

    def test_korean_speech_cues_are_scoped_to_the_bundled_chinese_profile(self):
        options = Options(local_model=DEFAULT_TRANSLATION_FILE, source_language='韩语')
        source = '바다는 영어로 뭐라 하나요?'
        custom = replace(options, glossary_language='简体中文', glossary=(('바다', '大海'),))
        self.assertEqual(translation_source(custom, source, (), translation_terms(custom, source)), source)
        for change in (dict(local_prompt='custom'), dict(local_model='other.gguf'), dict(source_language='日语'),
                       dict(target_language='英语'), dict(translation_mode='api')):
            alternate = replace(options, **change)
            self.assertEqual(translation_source(alternate, source, ()), source)
            self.assertEqual(translation_terms(alternate, '원신과 명조'), ())
            self.assertEqual(translation_source(alternate, '원신과 명조', ()), '원신과 명조')

    def test_room_and_target_language_are_both_required(self):
        rooms = {'youtube:one': {'简体中文': [['ぺこら', '佩克拉']], '英语': [['ぺこら', 'Pekora']]}}
        first = SimpleNamespace(platform='youtube', room_id='one')
        second = SimpleNamespace(platform='youtube', room_id='two')
        self.assertEqual(room_terms(rooms, first, '简体中文'), (('ぺこら', '佩克拉'),))
        self.assertEqual(room_terms(rooms, first, '英语'), (('ぺこら', 'Pekora'),))
        self.assertEqual(room_terms(rooms, second, '简体中文'), ())
        self.assertEqual(room_terms(rooms, first, '韩语'), ())

    def test_editor_format_is_bounded_and_rejects_ambiguous_duplicates(self):
        self.assertEqual(parse_terms('ぺこら = 佩克拉\nNintendo Switch = Nintendo Switch\n'),
                         (('ぺこら', '佩克拉'), ('Nintendo Switch', 'Nintendo Switch')))
        for invalid in ('missing separator', 'a = one\na = two', 'a = ', 'a' * 41 + ' = b',
                        '\n'.join(f'a{i} = b' for i in range(21))):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_terms(invalid)

    def test_only_matching_terms_are_selected_with_latin_word_boundaries(self):
        entries = (('go', '围棋'), ('FF14', '最终幻想14'), ('ぺこら', '佩克拉'))
        self.assertEqual(matched_terms(entries, 'good FF14を遊ぶ'), (('FF14', '最终幻想14'),))
        self.assertEqual(matched_terms(entries, 'GO! ぺこら'), (('go', '围棋'), ('ぺこら', '佩克拉')))

    def test_normal_english_and_quoted_foreign_words_cannot_masquerade_as_names(self):
        for source, output in [('This is good.', 'This 真好。'), ('「very cute」だね。', '这很「very cute」。')]:
            self.assertFalse(translation_matches(output, source, '简体中文'))
        terms = (('Nintendo Switch', 'Nintendo Switch'),)
        self.assertTrue(translation_matches('今天玩Nintendo Switch。', 'Nintendo Switchで遊ぶ。', '简体中文', terms))
        self.assertFalse(translation_matches('今天很Nintendo Switch。', '今日は楽しい。', '简体中文', terms))

    def test_prompt_and_validation_use_only_terms_for_the_selected_language(self):
        requests = []
        def opener(request, timeout):
            requests.append(json.loads(request.data))
            return io.BytesIO(json.dumps({'choices': [{'message': {'content': '今天玩FF14。'}}]}).encode())
        options = Options(endpoint='http://localhost/v1', glossary_language='简体中文',
                          glossary=(('FF14', 'FF14'), ('Unused', 'Unrelated')))
        self.assertEqual(translate('今日はFF14を遊ぶ。', options, opener=opener), ('今天玩FF14。', ''))
        prompt = requests[0]['messages'][0]['content']
        self.assertIn('FF14 = FF14', prompt)
        self.assertNotIn('Unused', prompt)
        mismatch = Options(endpoint='http://localhost/v1', glossary_language='英语', glossary=options.glossary)
        self.assertEqual(translate('今日はFF14を遊ぶ。', mismatch, opener=opener)[0], '')
        self.assertNotIn('术语', requests[-1]['messages'][0]['content'])

    def test_local_terms_have_a_separate_small_prompt_budget(self):
        entries = tuple((f'Term{i}', '译' * 20) for i in range(20))
        options = Options(glossary_language='简体中文', glossary=entries)
        terms = translation_terms(options, ' '.join(source for source, _target in entries))
        self.assertLessEqual(len(terms), 6)
        self.assertLessEqual(sum(len(' = '.join(term)) + 1 for term in terms), 120)

    def test_bundled_korean_translation_keeps_the_current_sentence_and_matching_terms(self):
        options = Options(local_model=DEFAULT_TRANSLATION_FILE, source_language='韩语')
        recent = ('Nice to meet you.', "I'm Mary.")
        terms = (('메리', '玛丽'),)
        prompt = translation_prompt(options, recent, terms)
        self.assertIn('메리 = 玛丽', prompt)
        self.assertNotIn(recent[-1], prompt)
        for changed in (dict(local_model='another.gguf'), dict(local_prompt='自定义'), dict(translation_mode='api'),
                        dict(target_language='英语'), dict(source_language='英语')):
            self.assertIn(recent[-1], translation_prompt(replace(options, **changed), recent, terms))

    def test_korean_game_abbreviation_uses_recent_gaming_evidence_and_respects_room_terms(self):
        options = Options(local_model=DEFAULT_TRANSLATION_FILE, source_language='韩语')
        recent = ('원신도 좋아합니다.',)
        text = '그리고 이제 롤인데요.'
        term = (('롤', '英雄联盟'),)
        self.assertEqual(translation_terms(options, text, recent), term)
        self.assertEqual(translation_terms(options, '롤을 잘하고 싶어서 넣은 게임이에요.'), term)
        self.assertEqual(translation_terms(options, text), ())
        for compound in ('롤케이크', '스크롤', '롤러코스터'):
            self.assertEqual(translation_terms(options, compound, recent), ())
        for other_meaning in ('보드게임에서 주사위 롤은 중요해요.', '저녁으로 캘리포니아 롤을 먹었어요.'):
            self.assertEqual(translation_terms(options, other_meaning, recent), ())
        self.assertEqual(translation_terms(options, '롤은 맛있어요.', ('방금 게임 끝났어요.',)), ())
        glossary = (('롤', 'LOL'),)
        self.assertEqual(translation_terms(replace(options, glossary_language='简体中文', glossary=glossary),
                                           text, recent), glossary)
        self.assertEqual(translation_terms(replace(options, target_language='繁体中文'), text, recent),
                         (('롤', '英雄聯盟'),))
        self.assertEqual(translation_terms(replace(options, local_model='another.gguf'), text, recent), ())

    def test_game_scene_requires_evidence_in_this_korean_sentence(self):
        options = Options(local_model=DEFAULT_TRANSLATION_FILE, source_language='韩语')
        text = '원신도 좋아합니다.'
        self.assertIn('电子游戏', translation_prompt(options, source=text))
        self.assertIn('电子游戏', translation_prompt(options, source='이 비디오 게임은 재밌어요.'))
        for unrelated in ('게임 이론을 공부해요.', '원신청자는 누구죠?', '잘 지내요?'):
            self.assertNotIn('电子游戏', translation_prompt(options, (text,), source=unrelated))
        self.assertNotIn('电子游戏', translation_prompt(options, terms=(('원신', '用户术语'),), source=text))
        for change in (dict(local_prompt='自定义'), dict(translation_mode='api'), dict(source_language='日语'),
                       dict(local_model='other.gguf'), dict(target_language='英语')):
            self.assertNotIn('电子游戏', translation_prompt(replace(options, **change), source=text))


if __name__ == '__main__':
    unittest.main()
