"""대본 자동 장면 분할과 이미지 검색어 추출.

웹에서 대본을 그대로 붙여 넣으면 문장 단위로 나눈 뒤, 목표 영상 길이에 맞는 장면 수로
묶습니다. 빈 줄(문단)은 장면 경계로 존중합니다. 각 장면에서 이미지 검색에 쓸 명사(키워드)를
간단한 규칙으로 뽑고, 자주 쓰는 낱말은 영어 검색어도 함께 만듭니다. (유료 AI 사용 없음)
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .subtitles import EMPHASIS_MARK

SECONDS_PER_SCENE = 6.0   # 장면 하나의 대략적인 길이(초)
MIN_SCENES, MAX_SCENES = 3, 12
CHARS_PER_SECOND = 4.6    # 한국어 AI 음성(+0%)이 1초에 읽는 글자 수(띄어쓰기 제외), 실측값


@dataclass
class PlannedScene:
    caption: str                       # 자막용 대사 (*강조* 포함)
    keywords: list[str] = field(default_factory=list)  # 이미지 검색어 (중요한 순)

    @property
    def text(self) -> str:
        return " ".join(self.caption.replace(EMPHASIS_MARK, "").split())


# ---------- 문장 나누기 ----------

_SENTENCE_END = re.compile(r"(?<=[.!?。…~])[\"'”’)\]]*\s+")


def _emphasis_closed(text: str) -> bool:
    return text.count(EMPHASIS_MARK) % 2 == 0


def clean_script(text: str) -> str:
    """주석(#으로 시작하는 줄)과 [지시문] 줄을 빼고 줄바꿈을 정리합니다."""
    lines = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if line.startswith("#") or re.fullmatch(r"\[[^\]]*\]", line):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def split_paragraphs(text: str) -> list[str]:
    return [" ".join(p.split()) for p in re.split(r"\n\s*\n", text) if p.strip()]


def split_sentences(paragraph: str) -> list[str]:
    """문장 부호 뒤에서 나눕니다. *강조* 안에서는 나누지 않습니다."""
    pieces = [p.strip() for p in _SENTENCE_END.split(paragraph) if p.strip()]
    out: list[str] = []
    buf = ""
    for piece in pieces:
        buf = f"{buf} {piece}".strip()
        if _emphasis_closed(buf):
            out.append(buf)
            buf = ""
    if buf:
        out.append(buf)
    return out


def _split_long(sentence: str, limit: int) -> list[str]:
    """너무 긴 문장은 쉼표나 띄어쓰기 근처의 가운데에서 둘로 나눕니다."""
    if _chars(sentence) <= limit:
        return [sentence]
    middle = len(sentence) // 2
    candidates = [m.end() for m in re.finditer(r",\s+|，\s*", sentence)]
    candidates = candidates or [m.start() for m in re.finditer(r"\s", sentence)]
    candidates = [c for c in candidates if _emphasis_closed(sentence[:c])]
    if not candidates:
        return [sentence]
    cut = min(candidates, key=lambda c: abs(c - middle))
    left, right = sentence[:cut].strip(), sentence[cut:].strip()
    if not left or not right:
        return [sentence]
    return _split_long(left, limit) + _split_long(right, limit)


def _chars(text: str) -> int:
    return len(re.sub(r"[\s*]", "", text))


def estimate_seconds(text: str, rate_percent: int = 0) -> float:
    return _chars(text) / CHARS_PER_SECOND / (1 + rate_percent / 100)


def scene_count(target_seconds: float, sentence_count: int) -> int:
    n = round(target_seconds / SECONDS_PER_SCENE)
    return max(1, min(sentence_count, max(MIN_SCENES, min(MAX_SCENES, n))))


def group_scenes(paragraphs: list[list[str]], n: int) -> list[str]:
    """문장들을 글자 수가 고르게 n개 안팎의 장면으로 묶습니다. 문단은 섞지 않습니다."""
    total = sum(_chars(s) for para in paragraphs for s in para)
    budget = max(1.0, total / max(1, n))
    scenes: list[str] = []
    for para in paragraphs:
        current: list[str] = []
        size = 0
        for sentence in para:
            c = _chars(sentence)
            if current and size + c > budget * 1.25 and size >= budget * 0.5:
                scenes.append(" ".join(current))
                current, size = [], 0
            current.append(sentence)
            size += c
        if current:
            scenes.append(" ".join(current))
    return scenes


def plan_scenes(script: str, target_seconds: float = 45) -> list[PlannedScene]:
    """대본 → 장면 목록 (검색어 포함)."""
    text = clean_script(script)
    paragraphs = [split_sentences(p) for p in split_paragraphs(text)]
    paragraphs = [p for p in paragraphs if p]
    if not paragraphs:
        return []
    sentences = [s for p in paragraphs for s in p]
    n = scene_count(target_seconds, max(len(sentences), round(target_seconds / SECONDS_PER_SCENE)))
    total = sum(_chars(s) for s in sentences)
    limit = max(20, int(total / max(1, n) * 1.6))
    paragraphs = [[piece for s in p for piece in _split_long(s, limit)] for p in paragraphs]
    captions = group_scenes(paragraphs, n)

    topic = extract_keywords(text, limit=3)
    scenes = []
    for caption in captions:
        kws = extract_keywords(caption, limit=3, context=text)
        for t in topic:  # 장면에서 못 찾으면 대본 전체 주제로 검색
            if t not in kws:
                kws.append(t)
        scenes.append(PlannedScene(caption=caption, keywords=kws))
    return scenes


# ---------- 검색어(명사) 뽑기 ----------

# 길이가 긴 것부터 떼어 냅니다.
_JOSA = sorted("""
에서부터 으로부터 이라고 에게서 한테서 이라는 이라도 이지만 이었다 였다
에서는 에게는 으로는 까지는 부터는 이라면
에서 에게 한테 께서 까지 부터 처럼 보다 으로 이나 이랑 하고 마다 조차 밖에 라고 라는 이며 이고 이다
은 는 이 가 을 를 에 의 도 만 로 와 과 나 랑 께
""".split(), key=len, reverse=True)

_STOPWORDS = set("""
그리고 그러나 하지만 그래서 그런데 또한 또는 그러면 따라서 그러니까 게다가 결국 사실 정말 진짜 너무 아주 매우 조금
많이 바로 다시 이미 아직 항상 가끔 자주 모두 모든 각각 여러 어떤 무슨 이런 그런 저런 이것 그것 저것 여기 거기 저기
우리 저희 여러분 당신 자신 누구 무엇 언제 어디 어떻게 왜 얼마나 얼마 하나 둘 셋 정도 때문 경우 이유 방법 생각 사람들
오늘 지금 이제 먼저 처음 마지막 다음 이번 하루 매일 것 수 등 중 때 곳 점 번 개 분 거 뭐 좀 더 덜 꼭 잘 못 안 왜냐하면
있습니다 없습니다 합니다 됩니다 입니다 했습니다 이죠 거죠 그렇죠 아닙니다 보세요 해요 돼요 알아볼까요 시작합니다
구독 좋아요 알림 댓글 영상 채널 쇼츠 그래 그래도 그때 이때 저때 하나 여덟 아홉 다섯 여섯 일곱 그의 그녀 이것이 번째
""".split())

_VERB_ENDINGS = ("니다", "세요", "까요", "어요", "아요", "해요", "에요", "예요", "지요", "네요", "군요", "는데",
                 "었다", "았다", "했다", "한다", "된다", "하다", "되다", "있다", "없다", "는다", "하게", "하고",
                 "해서", "하면", "하는", "되는", "있는", "없는", "했던", "하여", "려면", "도록", "면서", "지만",
                 "셔야", "해야", "어야", "아야", "운", "른", "픈", "쁜",
                 "다", "요", "죠", "고", "며", "면", "서", "게", "지", "던", "듯", "까")

# 자주 쓰는 한국어 낱말 → 영어 검색어 (무료 이미지 사이트는 영어 검색 결과가 더 많습니다)
KO_EN: dict[str, str] = {
    # 건강·몸
    "건강": "health", "물": "water drinking", "수분": "water", "운동": "exercise", "걷기": "walking",
    "산책": "walk park", "달리기": "running", "잠": "sleep", "수면": "sleep", "침대": "bed",
    "눈": "eyes", "시력": "eyesight", "치아": "teeth", "양치": "brushing teeth", "손": "hands",
    "손씻기": "washing hands", "허리": "back pain", "목": "neck", "거북목": "neck posture",
    "자세": "posture", "스트레칭": "stretching", "다이어트": "diet", "체중": "weight scale",
    "심장": "heart", "뇌": "brain", "피부": "skin care", "자외선": "sunlight", "햇빛": "sunlight",
    "병원": "hospital", "의사": "doctor", "약": "medicine", "스트레스": "stress", "명상": "meditation",
    "호흡": "breathing", "면역력": "immune health", "비타민": "vitamins", "혈압": "blood pressure",
    "근육": "muscle", "요가": "yoga", "피로": "tired", "두통": "headache", "감기": "cold flu",
    # 음식
    "음식": "food", "식사": "meal", "아침": "breakfast", "점심": "lunch", "저녁": "dinner",
    "커피": "coffee", "차": "tea", "밥": "rice meal", "채소": "vegetables", "과일": "fruit",
    "사과": "apple", "바나나": "banana", "고기": "meat", "생선": "fish", "우유": "milk",
    "빵": "bread", "설탕": "sugar", "소금": "salt", "라면": "ramen", "김치": "kimchi",
    "요리": "cooking", "주방": "kitchen", "식당": "restaurant", "카페": "cafe", "술": "alcohol drink",
    "계란": "eggs", "달걀": "eggs", "물병": "water bottle",
    # 자연·날씨
    "자연": "nature", "바다": "ocean", "하늘": "sky", "산": "mountain", "숲": "forest", "나무": "tree",
    "꽃": "flower", "강": "river", "호수": "lake", "비": "rain", "겨울": "winter snow",
    "여름": "summer", "봄": "spring flowers", "가을": "autumn", "날씨": "weather", "구름": "clouds",
    "태양": "sun", "달": "moon", "별": "stars night", "우주": "space galaxy", "지구": "earth planet",
    "환경": "environment", "기후": "climate", "바람": "wind", "불": "fire", "얼음": "ice",
    "해변": "beach", "섬": "island", "사막": "desert",
    # 동물
    "동물": "animals", "강아지": "puppy", "개": "dog", "고양이": "cat", "새": "bird", "물고기": "fish",
    "말": "horse", "소": "cow", "호랑이": "tiger", "곰": "bear", "사자": "lion", "토끼": "rabbit",
    # 사람·생활
    "사람": "people", "아이": "child", "아이들": "children", "어린이": "children", "아기": "baby",
    "엄마": "mother", "아빠": "father", "가족": "family", "부모": "parents", "친구": "friends",
    "노인": "elderly", "학생": "student", "학교": "school", "공부": "studying", "책": "books",
    "독서": "reading book", "선생님": "teacher", "회사": "office", "직장": "office work",
    "일": "work", "출근": "commute", "집": "home", "방": "room", "청소": "cleaning", "옷": "clothes",
    "쇼핑": "shopping", "여행": "travel", "휴가": "vacation", "사랑": "love couple", "결혼": "wedding",
    "행복": "happy", "웃음": "smile", "눈물": "tears sad", "감정": "emotion", "마음": "heart mind",
    "습관": "daily routine", "시간": "clock time", "시계": "clock", "아침형": "morning",
    "밤": "night city", "새벽": "dawn",
    # 돈·경제
    "돈": "money", "경제": "economy", "투자": "investment", "주식": "stock market", "저축": "saving money",
    "은행": "bank", "부자": "wealth", "월급": "salary", "가격": "price", "물가": "prices shopping",
    "부동산": "real estate", "카드": "credit card", "세금": "tax", "사업": "business", "성공": "success",
    # 기술
    "스마트폰": "smartphone", "휴대폰": "smartphone", "핸드폰": "smartphone", "컴퓨터": "computer",
    "인터넷": "internet", "인공지능": "artificial intelligence", "로봇": "robot", "게임": "video game",
    "자동차": "car", "차량": "car", "전기차": "electric car", "비행기": "airplane", "기차": "train",
    "버스": "bus", "지하철": "subway", "도로": "road", "도시": "city", "건물": "building",
    "카메라": "camera", "텔레비전": "television", "유튜브": "video", "과학": "science",
    "실험": "laboratory", "연구": "research", "기술": "technology", "에너지": "energy",
    # 역사·문화
    "역사": "history", "전쟁": "war", "장군": "general warrior", "왕": "king", "조선": "joseon korea palace",
    "고려": "goryeo korea", "한글": "hangul", "세종대왕": "king sejong", "이순신": "admiral yi sun-sin",
    "거북선": "turtle ship", "임진왜란": "joseon war", "궁궐": "palace", "경복궁": "gyeongbokgung",
    "한국": "korea", "서울": "seoul", "부산": "busan", "제주도": "jeju island", "일본": "japan",
    "중국": "china", "미국": "united states", "세계": "world map", "나라": "country flag",
    "문화": "culture", "음악": "music", "노래": "singing", "영화": "movie", "그림": "painting",
    "예술": "art", "축구": "soccer", "야구": "baseball", "올림픽": "olympics", "스포츠": "sports",
    "배": "ship", "바다전투": "naval battle", "군대": "army", "평화": "peace", "학자": "scholar",
    "신하": "court officials", "글자": "letters writing", "편지": "letter", "종이": "paper",
}


def strip_josa(word: str) -> str:
    """'바다에서' → '바다', '음식에도' → '음식'. 사전에 있는 낱말은 그대로 둡니다."""
    once = _strip_josa_once(word)
    return _strip_josa_once(once) if once != word and len(once) >= 2 else once


def _strip_josa_once(word: str) -> str:
    if word in KO_EN:
        return word
    for josa in _JOSA:
        if word.endswith(josa) and len(word) > len(josa):
            stem = word[: -len(josa)]
            # 한 글자 조사를 떼고 한 글자가 남으면 사전에 없는 한 버립니다 (예: 깊은 → 깊).
            return stem
    return word


def _looks_like_verb(word: str) -> bool:
    return word.endswith(_VERB_ENDINGS) and word not in KO_EN


def candidate_words(text: str) -> list[str]:
    words = []
    for raw in re.findall(r"[가-힣A-Za-z0-9]+", text.replace(EMPHASIS_MARK, " ")):
        if raw.isdigit() or raw in _STOPWORDS:
            continue
        if re.fullmatch(r"[A-Za-z]+", raw):
            if len(raw) >= 3:
                words.append(raw.lower())
            continue
        if _looks_like_verb(raw):
            continue
        stem = strip_josa(raw)
        if stem in _STOPWORDS or _looks_like_verb(stem) or len(stem) < 1:
            continue
        if len(stem) == 1 and stem not in KO_EN:
            continue
        words.append(stem)
    return words


def extract_keywords(text: str, limit: int = 3, context: str | None = None) -> list[str]:
    """중요해 보이는 명사를 뽑습니다. *강조*한 말과 사전에 있는 말을 먼저 고릅니다."""
    words = candidate_words(text)
    if not words:
        return []
    emphasized = set(candidate_words(" ".join(re.findall(r"\*([^*]+)\*", text))))
    freq = Counter(words)
    ctx_freq = Counter(candidate_words(context)) if context else Counter()
    first_pos = {}
    for i, w in enumerate(words):
        first_pos.setdefault(w, i)

    def score(w: str) -> float:
        s = freq[w] * 1.0 + ctx_freq[w] * 0.3
        if w in KO_EN:
            s += 3
        if w in emphasized:
            s += 2.5
        if len(w) >= 2:
            s += 0.5
        return s - first_pos[w] * 0.01

    return sorted(freq, key=score, reverse=True)[:limit]


def search_queries(keyword: str) -> list[str]:
    """이미지 검색에 쓸 검색어: 영어(사전에 있으면) → 원래 낱말."""
    out = []
    en = KO_EN.get(keyword)
    if en:
        out.append(en)
    out.append(keyword)
    return out
