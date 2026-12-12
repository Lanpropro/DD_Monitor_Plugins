"""Korean speech cues for the bundled Chinese translator."""
import re


_HOW_TO_SAY = re.compile(r'([가-힣]{1,15})[은는] ((?:영|일본|중국|한국|스페인|독일|프랑스)어로) '
                         r'뭐라(?:고)? (하나요|해요|하지|하죠|합니까)[?？]')
_THANKS = re.compile(r'^(다들|여러분) (?=(?:(?:너무|정말|진짜|너무나) )?(?:감사(?:해요|합니다)|고마워))')
_GAME_NAMES = {
    '원신': ('原神', '原神'), '명조': ('鸣潮', '鳴潮'), '스타레일': ('星穹铁道', '星穹鐵道'),
    '리그 오브 레전드': ('英雄联盟', '英雄聯盟'), '오버워치': ('守望先锋', '鬥陣特攻'),
    '발로란트': ('无畏契约', '特戰英豪'), '마인크래프트': ('我的世界', '我的世界'),
}
_TITLE = re.compile(r'(?<!\w)(' + '|'.join(_GAME_NAMES) + r')'
                    r'(?=(?:을|를|은|는|이|가|도|의|에|에서|과|와|입니다|인데요)?(?!\w))')
_CORRECTION = re.compile(r' 아니 (?:너가|네가|니가) ([가-힣]+) 것이 아니라니까[.!！]?$')


def spoken_source(text, traditional, *, has_terms):
    # Separate the word being asked about from the question. The small model
    # otherwise answers the speaker or drops the topic altogether.
    question = _HOW_TO_SAY.fullmatch(text)
    if question:
        return f'{question[1]}. {question[2]} 뭐라고 {question[3]}?'
    # For lists, substitute names in place. Sending the same names again in
    # the prompt can exhaust the live translation budget before the last one.
    if len(set(_TITLE.findall(text))) >= 2 and not re.search('서체|글꼴|폰트|왕조', text):
        return _TITLE.sub(lambda m: _GAME_NAMES[m[1]][traditional], text)
    # Omit a run of hesitation sounds between clauses, but retain a standalone
    # response. Repeated intensifiers still carry emphasis.
    text = re.sub(r'(?<=, )(음|어)(?:, \1){2,}, (?=[가-힣])', '', text)
    text = re.sub(r'(?<!\w)(음|어)(?:, \1){2,}(?!\w)', r'\1', text)
    text, emphasis = re.subn(r'(?<!\w)많이(?: 많이){2,}(?!\w)', '많이 많이', text)
    # A new topic introduced with 자 can otherwise merge with the prior
    # sentence, making the model continue a fragment as a name.
    if emphasis or (not has_terms and re.search(r'[.?!] 자 ', text)):
        text = re.sub(r'([.?!]) +', r'\1\n', text)
    return _THANKS.sub(r'\1, ', text)


def spoken_terms(text, traditional):
    if re.search(r'(?<!\w)그쵸[,，?!？\s]+그쵸(?!\w)', text):
        return (('그쵸', '對吧' if traditional else '对吧'),)
    if re.search(r'(?<!\w)알겠냐[?？]$', text):
        return (('알겠냐', '聽懂了嗎' if traditional else '听懂了吗'),)
    if re.search(r'(?<!\w)인사해[.,!\s]+안녕', text):
        return (('인사해', '打個招呼' if traditional else '打个招呼'),)
    if '여러분' in text and (departure := re.search(r'(?<!\w)저 ?갑니다(?!\w)', text)):
        return ((departure[0], '我要走了'),)
    return ()


def correction_source(text):
    # Require a direct second-person correction and the attributive ㄹ
    # ending of the verb. Possessive phrases such as 내 것이 are unrelated.
    match = _CORRECTION.search(text)
    if match and (ord(match[1][-1]) - ord('가')) % 28 == 8:
        return text[:match.start()] + '. 아니, ' + text[match.start() + len(' 아니 '):]
    return text
