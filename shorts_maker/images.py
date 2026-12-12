"""장면별 무료 이미지 자동 검색·다운로드와 대체 이미지 만들기.

검색 순서 (API 키가 있는 서비스는 키를 넣었을 때만 사용, 모두 무료):
1. Pexels   (환경변수 PEXELS_API_KEY가 있을 때)
2. Pixabay  (환경변수 PIXABAY_API_KEY가 있을 때)
3. Openverse (키 없이 사용, CC 라이선스 이미지 중 상업적 이용·수정 가능한 것만)
4. Wikimedia Commons (키 없이 사용, 자유 라이선스)

어디에서도 못 찾거나 인터넷이 안 되면 그라데이션 대체 이미지를 만들어 씁니다.
그래서 이미지 검색이 실패해도 영상 제작은 멈추지 않습니다.
출처 표기가 필요한 이미지(CC BY 등)는 credits 정보로 돌려줍니다.
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

log = logging.getLogger(__name__)

USER_AGENT = "KoreanShortsMaker/1.0 (open-source shorts video tool; python-requests)"
MAX_DOWNLOAD_BYTES = 15 * 1024 * 1024
MIN_SIDE = 500           # 너무 작은 이미지는 쓰지 않음
MAX_SIDE = 2400          # 저장할 때 긴 변 최대 크기
TIMEOUT = 10


@dataclass
class Candidate:
    url: str
    source: str            # pexels | pixabay | openverse | wikimedia
    credit: str = ""       # 작가 이름
    license: str = ""      # 라이선스 이름
    page: str = ""         # 원본 페이지 주소
    width: int = 0
    height: int = 0

    @property
    def portrait_score(self) -> float:
        if not self.width or not self.height:
            return 0.0
        ratio = self.height / self.width  # 세로 화면은 1.78
        return -abs(min(ratio, 1.78) - 1.78)


@dataclass
class ImageResult:
    path: Path
    keyword: str
    candidate: Candidate | None = None  # None이면 대체 이미지

    @property
    def is_fallback(self) -> bool:
        return self.candidate is None

    def credit_line(self) -> str:
        c = self.candidate
        if c is None:
            return ""
        parts = [p for p in (c.credit and f"작가: {c.credit}", c.license, c.source, c.page) if p]
        return " / ".join(parts)


# ---------- 검색 서비스 ----------

def _session():
    import requests
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def search_pexels(session, query: str, key: str) -> list[Candidate]:
    r = session.get("https://api.pexels.com/v1/search", timeout=TIMEOUT,
                    params={"query": query, "orientation": "portrait", "per_page": 15},
                    headers={"Authorization": key})
    r.raise_for_status()
    return [Candidate(p["src"].get("large2x") or p["src"]["original"], "pexels",
                      p.get("photographer", ""), "Pexels License", p.get("url", ""),
                      p.get("width", 0), p.get("height", 0))
            for p in r.json().get("photos", [])]


def search_pixabay(session, query: str, key: str) -> list[Candidate]:
    r = session.get("https://pixabay.com/api/", timeout=TIMEOUT,
                    params={"key": key, "q": query, "image_type": "photo", "safesearch": "true",
                            "per_page": 20, "lang": "ko", "orientation": "vertical"})
    r.raise_for_status()
    return [Candidate(h["largeImageURL"], "pixabay", h.get("user", ""), "Pixabay License",
                      h.get("pageURL", ""), h.get("imageWidth", 0), h.get("imageHeight", 0))
            for h in r.json().get("hits", [])]


def search_openverse(session, query: str) -> list[Candidate]:
    r = session.get("https://api.openverse.org/v1/images/", timeout=TIMEOUT,
                    params={"q": query, "license_type": "commercial,modification",
                            "page_size": 20, "mature": "false"})
    r.raise_for_status()
    out = []
    for item in r.json().get("results", []):
        lic = f"CC {item.get('license', '').upper()} {item.get('license_version', '')}".strip()
        if item.get("license") in ("cc0", "pdm"):
            lic = item["license"].upper()
        out.append(Candidate(item["url"], "openverse", item.get("creator") or "", lic,
                             item.get("foreign_landing_url") or "",
                             item.get("width") or 0, item.get("height") or 0))
    return out


def search_wikimedia(session, query: str) -> list[Candidate]:
    r = session.get("https://commons.wikimedia.org/w/api.php", timeout=TIMEOUT, params={
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"filetype:bitmap {query}", "gsrnamespace": 6, "gsrlimit": 15,
        "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1600,
    })
    r.raise_for_status()
    pages = (r.json().get("query") or {}).get("pages") or {}
    out = []
    for page in sorted(pages.values(), key=lambda p: p.get("index", 0)):
        info = (page.get("imageinfo") or [{}])[0]
        if info.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
            continue
        meta = info.get("extmetadata") or {}

        def value(name: str) -> str:
            return re.sub(r"<[^>]+>", "", (meta.get(name) or {}).get("value", "")).strip()

        out.append(Candidate(info.get("thumburl") or info.get("url", ""), "wikimedia",
                             value("Artist")[:80], value("LicenseShortName"),
                             info.get("descriptionurl", ""),
                             info.get("thumbwidth") or info.get("width", 0),
                             info.get("thumbheight") or info.get("height", 0)))
    return out


def _providers() -> list[tuple[str, Callable]]:
    providers: list[tuple[str, Callable]] = []
    pexels, pixabay = os.environ.get("PEXELS_API_KEY"), os.environ.get("PIXABAY_API_KEY")
    if pexels:
        providers.append(("pexels", lambda s, q: search_pexels(s, q, pexels)))
    if pixabay:
        providers.append(("pixabay", lambda s, q: search_pixabay(s, q, pixabay)))
    providers.append(("openverse", search_openverse))
    providers.append(("wikimedia", search_wikimedia))
    return providers


# ---------- 다운로드 ----------

def save_image_bytes(data: bytes, dest: Path) -> Path:
    """이미지 바이트를 검사한 뒤 RGB JPEG로 저장합니다. 이미지가 아니면 ValueError."""
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)
    except Exception as exc:
        raise ValueError("이미지 파일이 아니거나 손상되었습니다.") from exc
    if min(img.size) < MIN_SIDE // 2:
        raise ValueError("이미지가 너무 작습니다.")
    img = img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, "JPEG", quality=90)
    return dest


def download(session, url: str, dest: Path) -> Path:
    with session.get(url, timeout=TIMEOUT, stream=True) as r:
        r.raise_for_status()
        if not r.headers.get("Content-Type", "image/").startswith("image/"):
            raise ValueError("이미지가 아닙니다.")
        buf = io.BytesIO()
        for chunk in r.iter_content(64 * 1024):
            buf.write(chunk)
            if buf.tell() > MAX_DOWNLOAD_BYTES:
                raise ValueError("이미지가 너무 큽니다.")
    return save_image_bytes(buf.getvalue(), dest)


# ---------- 대체 이미지 ----------

PALETTES = [
    ("#0f2027", "#2c5364"), ("#1e3c72", "#2a5298"), ("#42275a", "#734b6d"),
    ("#134e5e", "#71b280"), ("#3a1c71", "#d76d77"), ("#232526", "#414345"),
    ("#0b486b", "#f56217"), ("#355c7d", "#c06c84"), ("#141e30", "#243b55"),
    ("#2b5876", "#4e4376"), ("#16222a", "#3a6073"), ("#5c258d", "#4389a2"),
]


def make_fallback_image(dest: Path, seed_text: str, width: int = 1080, height: int = 1920) -> Path:
    """검색 결과가 없을 때 쓸 부드러운 그라데이션 배경을 만듭니다."""
    from PIL import Image, ImageDraw, ImageFilter
    seed = int(hashlib.sha1(seed_text.encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random(seed)
    top, bottom = PALETTES[seed % len(PALETTES)]

    def rgb(h: str) -> tuple[int, int, int]:
        return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))

    t, b = rgb(top), rgb(bottom)
    small_w, small_h = width // 4, height // 4
    img = Image.new("RGB", (small_w, small_h))
    px = img.load()
    for y in range(small_h):
        for x in range(small_w):
            k = min(1.0, max(0.0, y / small_h * 0.85 + x / small_w * 0.15))
            px[x, y] = tuple(int(t[i] + (b[i] - t[i]) * k) for i in range(3))
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for _ in range(7):
        r = rng.randint(small_w // 6, small_w // 2)
        cx, cy = rng.randint(0, small_w), rng.randint(0, small_h)
        alpha = rng.randint(25, 60)
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 255, 255, alpha))
    overlay = overlay.filter(ImageFilter.GaussianBlur(small_w / 12))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    img = img.resize((width, height), Image.BICUBIC)
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, "JPEG", quality=90)
    return dest


# ---------- 장면별 찾기 ----------

class ImageFinder:
    """키워드 목록으로 이미지를 찾아 저장합니다. 같은 이미지를 두 번 쓰지 않습니다."""

    def __init__(self, enabled: bool = True, session=None,
                 providers: list[tuple[str, Callable]] | None = None):
        self.enabled = enabled
        self.session = session
        self.providers = providers if providers is not None else _providers()
        self.used: set[str] = set()
        self._cache: dict[tuple[str, str], list[Candidate]] = {}
        self._failed: set[str] = set()   # 실패한 서비스는 이번 작업에서 건너뜀

    def _search(self, name: str, fn: Callable, query: str) -> list[Candidate]:
        key = (name, query)
        if key not in self._cache:
            try:
                self._cache[key] = fn(self.session, query)
            except Exception as exc:  # 네트워크 오류, 사용량 제한 등
                log.warning("이미지 검색 실패 (%s, %s): %s", name, query, exc)
                self._failed.add(name)
                self._cache[key] = []
        return self._cache[key]

    def find(self, keywords: Iterable[str], dest: Path, queries: Callable[[str], list[str]],
             extra_queries: Iterable[str] = ()) -> ImageResult:
        keywords = list(keywords)
        if self.enabled:
            if self.session is None:
                self.session = _session()
            tries = [(kw, q) for kw in keywords for q in queries(kw)]
            tries += [(q, q) for q in extra_queries if q]
            for keyword, query in tries:
                for name, fn in self.providers:
                    if name in self._failed:
                        continue
                    found = self._try_candidates(self._search(name, fn, query), dest)
                    if found:
                        return ImageResult(dest, keyword, found)
        make_fallback_image(dest, " ".join(keywords) or dest.stem)
        return ImageResult(dest, keywords[0] if keywords else "", None)

    def _try_candidates(self, candidates: list[Candidate], dest: Path) -> Candidate | None:
        fresh = [c for c in candidates if c.url and c.url not in self.used
                 and (not c.width or min(c.width, c.height) >= MIN_SIDE)]
        fresh.sort(key=lambda c: c.portrait_score, reverse=True)
        for cand in fresh[:3]:
            self.used.add(cand.url)
            try:
                download(self.session, cand.url, dest)
                return cand
            except Exception as exc:
                log.info("이미지 다운로드 실패: %s (%s)", cand.url, exc)
        return None


def credits_text(results: list[ImageResult]) -> str:
    lines = [f"장면 {i}: {r.credit_line()}" for i, r in enumerate(results, 1) if r.candidate]
    if not lines:
        return ""
    return "이미지 출처 (영상 설명란에 붙여 넣으세요)\n" + "\n".join(lines)
