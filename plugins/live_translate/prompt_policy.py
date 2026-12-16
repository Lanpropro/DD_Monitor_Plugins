"""Editable translation templates; output language validation remains separate."""
import re
from pathlib import Path

try:
    from .glossary import matched_terms
    from .korean_translation import correction_source, spoken_source, spoken_terms
    from .options import DEFAULT_TRANSLATION_FILE
except ImportError:
    from glossary import matched_terms
    from korean_translation import correction_source, spoken_source, spoken_terms
    from options import DEFAULT_TRANSLATION_FILE

LOCAL_PROMPT = '将{source_language}翻译成{target_language}，只输出译文。/no_think'
CONTEXT_RULE = '只翻译当前用户消息。'
API_PROMPT = ('把用户提供的{source_language}原文准确翻译成{target_language}。'
              '只输出{target_language}译文，不要解释、前缀、说话者标签或直播状态提示。'
              '保留原意、否定、疑问和语气，不添加原文没有的内容。'
              '普通词句必须翻译；只有人名、游戏名等专有名词可以保留原文，必要时用引号括起。/no_think')

# In conversation, a negative adjective question may ask the listener to agree
# with a positive evaluation. Require both its scope and that prior evaluation.
_ADJECTIVE_READINGS = {'可愛': 'かわい', '面白': 'おもしろ', '難し': 'むずかし', '大き': 'おおき'}
_BOTH_QUESTION = re.compile(r'(?:どっちも|どちらも|両方とも)([一-龯々]{1,3}[ぁ-ゖ]{0,3}|'
                            + '|'.join(_ADJECTIVE_READINGS.values()) + r')くない[？?]$')
_QUOTE = re.compile(r'[「」『』“”"（）()]')
_NEGATIVE_CUE = re.compile(r'全然|全く|まったく|少しも|ちっとも|決して|一切|あまり|あんまり|さほど|別に|大して')
_DISAGREEMENT = re.compile(r'いや[、。]|そう(?:は)?思わない|そう(?:じゃ|では)ない|それは(?:違う|ちがう)')
_TOPIC_CHANGE = re.compile(r'ところで|そういえば|それより|話(?:は|が|を)?(?:変|かわ)|別の話|別件|次の話|次は|今度は')
_NEGATIVE_END = re.compile(r'(?:ない|なかった|ません|違う|ちがう)(?:んだ|です)?[よねな]*[。！!？?]*$')
_EXCESS = r'(?:すぎる|過ぎる)'
# Only recognise unambiguous adjective stems here: 時が過ぎる describes
# passing time and a malformed 難しいすぎる is not reliable contrary evidence.
_OTHER_STEMS = '|'.join((*_ADJECTIVE_READINGS, *_ADJECTIVE_READINGS.values(), '[一-龯々]'))
_OTHER_EVALUATION = re.compile(r'(?:[一-龯々][ぁ-ゖ]{0,3}い|(?:' + _OTHER_STEMS + ')' + _EXCESS
                               + r')(?:です|んだ)?[よねな]*[。！!？?]*$')
# Write exact hundreds as digits for MT. Leave estimates, larger numerals
# and lexical compounds such as 百倍速 intact.
_DIGITS = '一二三四五六七八九'
_EXACT_HUNDREDS = re.compile(r'(?<![\d〇零一二三四五六七八九十百千万億兆数何幾])'
                             r'([一二三四五六七八九]?)百倍(?=$|[ぁ-ゖ\s、。！？!?,.」』）)])')
_BROADCAST_ABILITY = re.compile(r'配信でき(?:る|ない)(?:[ぁ-ゖ、\s]*と思(?:う|います)|かな|かも|よね|[よねか])?[。！？!?]*')
_DISTRIBUTION_TOPIC = re.compile(r'メール|メルマガ|通知|ニュース|新曲|楽曲|映画|動画配信|配送')


def translation_source(options, text, evidence, terms=()):
    """Prepare only the model input; the displayed ASR text stays verbatim."""
    if direct_local_korean(options):
        if terms and options.glossary_language == options.target_language and matched_terms(options.glossary, text):
            return text
        return spoken_source(correction_source(text), options.target_language == '繁体中文', has_terms=bool(terms))
    if '百倍' in text and not terms and direct_local_japanese(options):
        text = _EXACT_HUNDREDS.sub(lambda m: f'{1 + _DIGITS.index(m[1] or "一")}00倍', text)
    if (not evidence or options.translation_mode != 'local' or options.local_prompt.strip()
            or options.source_language != '日语' or options.target_language not in ('简体中文', '繁体中文', '中文')):
        return text
    match = _BOTH_QUESTION.search(text)
    if (not match or _QUOTE.search(text) or _NEGATIVE_CUE.search(text)
            or _DISAGREEMENT.search(text) or _TOPIC_CHANGE.search(text)):
        return text
    stem = match[1]
    if stem.endswith(('な', 'た')):  # できなくない, 買いたくない
        return text
    spellings = next(((kanji, kana) for kanji, kana in _ADJECTIVE_READINGS.items()
                      if stem in (kanji, kana)), (stem,))
    predicate = re.compile('|'.join(map(re.escape, spellings)))
    positive_end = re.compile('(?:' + predicate.pattern + ')(?:い|' + _EXCESS
                              + r')(?:(?:んだ|です)(?:よ)?[ねな]?|よ[ねな]?|[ねな])?[。！!]*$')
    for distance, previous in enumerate(reversed(evidence[-3:])):
        for sentence in reversed(re.findall(r'[^。！？!?]+[。！？!?]*', previous)):
            if _DISAGREEMENT.search(sentence) or _TOPIC_CHANGE.search(sentence) or _NEGATIVE_END.search(sentence):
                return text
            if not predicate.search(sentence):
                if _OTHER_EVALUATION.search(sentence):
                    return text
                continue
            # A third-back assessment is weaker: use it only when the speaker
            # stated the quality itself, without naming a different subject.
            positive = positive_end.fullmatch(sentence.strip()) if distance == 2 else positive_end.search(sentence)
            if positive and not (_QUOTE.search(previous) or _NEGATIVE_CUE.search(sentence) or 'だけ' in sentence):
                return text[:match.start()] + '両方とも' + stem + 'いよね？'
            return text
    return text


def local_context(context):
    return tuple(' '.join(text.split())[:80] for text in context[-2:] if text.strip())


def _direct_local_chinese(options, source_language):
    # The bundled small model can translate an earlier sentence even when the
    # system message explicitly labels it as context. Keep its glossary and
    # separate agreement evidence, but give it just one sentence to translate.
    return (options.translation_mode == 'local' and not options.local_prompt.strip()
            and Path(options.local_model).name.casefold() == DEFAULT_TRANSLATION_FILE.casefold()
            and options.source_language == source_language and options.target_language in ('中文', '简体中文', '繁体中文'))


def direct_local_korean(options):
    return _direct_local_chinese(options, '韩语')


def direct_local_japanese(options):
    return _direct_local_chinese(options, '日语')


# 롤 also describes a roll. Match the standalone game abbreviation and its
# common particles, and require a gaming cue before supplying a Chinese name.
_LEAGUE = re.compile(r'(?:^|[.!?。！？]\s*)(?:(?:그리고|그래서|이제|다음은)\s+)*'
                     r'롤(?:은|는|이|을|도|에|에서|인데요|입니다)?(?!\w)')
_GAME_TOPIC = re.compile(r'(?<!\w)(?:비디오\s?게임|리그 오브 레전드|원신|스타레일)'
                         r'(?:을|를|은|는|이|가|도|의|에|에서|과|와|입니다|인데요)?(?!\w)')
_GAME_WORD = re.compile(r'(?<!\w)게임')


def translation_terms(options, source, context=()):
    terms = matched_terms(options.glossary, source) if options.glossary_language == options.target_language else ()
    if not terms and direct_local_korean(options):
        traditional = options.target_language == '繁体中文'
        if _LEAGUE.search(source) and (_GAME_WORD.search(source)
                                      or any(_GAME_TOPIC.search(line) for line in (*context[-2:], source))
                                      or any(_LEAGUE.search(line) and _GAME_WORD.search(line) for line in context[-2:])):
            return (('롤', '英雄聯盟' if traditional else '英雄联盟'),)
        if correction_source(source) != source:
            return (('것이 아니라니까', '不應該' if traditional else '不应该'),)
        terms = spoken_terms(source, traditional)
    # Bare 配信できる can mean "can broadcast". 播出 does not imply a live
    # broadcast. An explicit distribution topic or room glossary takes priority.
    if (not terms and _BROADCAST_ABILITY.fullmatch(source) and direct_local_japanese(options)
            and not any(_DISTRIBUTION_TOPIC.search(previous) for previous in context[-2:])):
        return (('配信', '播出'),)
    if options.translation_mode != 'local':
        return terms
    result, size = [], 0
    for term in terms:
        size += len(' = '.join(term)) + 1
        if len(result) >= 6 or size > 120:
            break
        result.append(term)
    return tuple(result)


def hy_korean_instruction(options, terms):
    """Use the translation model's single-user format only for the tested GGUF."""
    if (options.translation_mode != 'local' or options.local_prompt.strip()
            or options.source_language != '韩语' or options.target_language not in ('简体中文', '中文')
            or Path(options.local_model).name.casefold() != 'hy-mt1.5-1.8b-q4_k_m.gguf'):
        return ''
    instruction = '将以下文本翻译为中文，注意只需要输出翻译后的结果，不要额外解释：'
    if terms:
        entries = '\n'.join(f'{original} 翻译成 {target}' for original, target in terms)
        instruction = f'参考下面的翻译：\n{entries}\n\n{instruction}'
    return instruction


def translation_prompt(options, context=(), terms=(), *, source=''):
    custom = options.local_prompt if options.translation_mode == 'local' else options.api_prompt
    template = custom.strip() or (LOCAL_PROMPT if options.translation_mode == 'local' else API_PROMPT)
    prompt = template.replace('{source_language}', options.source_language).replace('{target_language}', options.target_language)
    if custom.strip():
        prompt += f'\n只输出{options.target_language}译文，不输出说明或标签。/no_think'
    if terms:
        prompt += '\n术语（仅匹配原文时采用）：\n' + '\n'.join(' = '.join(term) for term in terms)
    elif direct_local_korean(options) and _GAME_TOPIC.search(source):
        prompt += '\n这段话在谈电子游戏。请保留每个游戏名。'
    if options.translation_mode == 'local':
        single_source = direct_local_japanese(options) or direct_local_korean(options)
        background = () if single_source else local_context(context)
        if background:
            prompt += '\n背景原文（仅理解指代，勿翻译、续写或回抄）：\n' + '\n'.join(background)
            prompt += '\n' + CONTEXT_RULE
    elif context:
        prompt += '\n前文仅用于理解指代，不要重复翻译或输出：\n' + '\n'.join(context[-2:])
    return prompt
