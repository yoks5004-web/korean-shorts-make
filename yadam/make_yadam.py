"""야담수첩(7번 야담 포맷) 세로 쇼츠 렌더러.

사용법:
    python yadam/make_yadam.py yadam/day5_ice/project.json -o yadam/day5_ice/output/day5_ice.mp4

project.json 형식은 yadam/day5_ice/project.json 참고.
컷마다 media/cutN.mp4 (또는 .mov/.webm/.jpg/.png)가 있으면 상단 65% 영역에 넣고,
없으면 교체 안내용 임시 화면을 그립니다. 실사 클립을 넣고 다시 실행하면 그대로 완성본이 됩니다.

레이아웃 (1080x1920, 24fps)
  - 상단 0~1248: 실사 영상 + 헤더(좌 배지, 우 출처 배지, 2줄 제목)
  - 하단 1248~1920: 다크 우드·차콜 배경, 2단 축소·전환 자막 박스, 골드 구독 문구
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1080, 1920
SPLIT = 1248
FPS = 24

GOLD = (226, 184, 92)
GOLD_LIGHT = (246, 214, 140)
WHITE = (255, 255, 255)
YELLOW = (255, 214, 0)

VIDEO_EXT = (".mp4", ".mov", ".webm", ".mkv")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")


# ---------------------------------------------------------------- fonts
def _find_font(names: list[str], ttc_hint: str = "KR") -> tuple[str, int]:
    dirs = ["/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.fonts"),
            "C:/Windows/Fonts", "/Library/Fonts", "/System/Library/Fonts"]
    for name in names:
        for d in dirs:
            for root, _, files in os.walk(d):
                if name in files:
                    path = os.path.join(root, name)
                    idx = 0
                    if path.lower().endswith(".ttc"):
                        for i in range(10):
                            try:
                                f = ImageFont.truetype(path, 20, index=i)
                            except OSError:
                                break
                            if ttc_hint in " ".join(f.getname()):
                                idx = i
                                break
                    return path, idx
    raise SystemExit(f"글꼴을 찾지 못했습니다: {names}")


FONT_BLACK = _find_font(["NotoSansCJK-Black.ttc", "NanumSquareEB.ttf", "malgunbd.ttf"])
FONT_BOLD = _find_font(["NotoSansCJK-Bold.ttc", "NanumSquareB.ttf", "malgunbd.ttf"])
FONT_SERIF = _find_font(["NotoSerifCJK-Black.ttc", "NotoSerifCJK-Bold.ttc", "NotoSansCJK-Bold.ttc"])


def font(spec: tuple[str, int], size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(spec[0], size, index=spec[1])


# ---------------------------------------------------------------- data
@dataclass
class Cut:
    narration: str
    boxes: list[list[str]]
    media_hint: str = ""
    zoom: tuple[float, float] = (1.0, 1.05)
    tint: tuple[int, int, int] = (60, 50, 40)
    # filled at runtime
    audio: Path | None = None
    audio_dur: float = 0.0
    start: float = 0.0
    dur: float = 0.0
    switch: float = 0.0  # seconds from cut start where box 2 replaces box 1
    media: Path | None = None
    sentences: list[tuple[float, float, str]] = field(default_factory=list)


# ---------------------------------------------------------------- TTS
def _proxy() -> str | None:
    return os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or None


async def _tts_one(text: str, voice: str, rate: str, out: Path) -> list[tuple[float, float, str]]:
    import edge_tts

    kwargs = {"rate": rate}
    if _proxy():
        kwargs["proxy"] = _proxy()
    try:
        comm = edge_tts.Communicate(text, voice, boundary="SentenceBoundary", **kwargs)
    except TypeError:
        comm = edge_tts.Communicate(text, voice, **kwargs)
    sentences = []
    with open(out, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] in ("SentenceBoundary", "WordBoundary"):
                s = chunk["offset"] / 1e7
                sentences.append((s, s + chunk["duration"] / 1e7, chunk["text"]))
    return sentences


def probe_duration(path: Path) -> float:
    out = subprocess.check_output(["ffprobe", "-v", "0", "-show_entries", "format=duration",
                                   "-of", "csv=p=0", str(path)])
    return float(out)


# ---------------------------------------------------------------- static layers
def wood_panel() -> Image.Image:
    """다크 우드·차콜 하단 배경."""
    h = H - SPLIT
    rng = np.random.default_rng(7)
    y = np.arange(h)[:, None].astype(np.float32)
    x = np.arange(W)[None, :].astype(np.float32)
    warp = np.zeros((h, W), np.float32)
    for k in range(5):
        fy, fx = rng.uniform(0.002, 0.012), rng.uniform(0.001, 0.006)
        warp += rng.uniform(4, 14) * np.sin(y * fy + x * fx + rng.uniform(0, 6.28))
    grain = np.sin((y + warp) * 0.11) * 0.5 + 0.5
    grain = grain ** 3
    fine = rng.normal(0, 1, (h, W)).astype(np.float32)
    fine = np.array(Image.fromarray(((fine * 20) + 128).clip(0, 255).astype(np.uint8))
                    .filter(ImageFilter.BoxBlur(1)),
                    np.float32) / 255 - 0.5
    base = np.array([34, 26, 21], np.float32)
    dark = np.array([20, 16, 14], np.float32)
    lum = grain[..., None] * 0.55 + fine[..., None] * 0.35
    img = dark + (base - dark) * (lum + 0.4)
    # 부드러운 비네팅
    vy = (np.linspace(-1, 1, h)[:, None]) ** 2
    vx = (np.linspace(-1, 1, W)[None, :]) ** 2
    vig = 1 - 0.35 * (vx * 0.6 + vy * 0.4)
    img = img * vig[..., None]
    panel = Image.fromarray(img.clip(0, 255).astype(np.uint8), "RGB")
    d = ImageDraw.Draw(panel)
    # 경계 골드 라인
    d.rectangle([0, 0, W, 5], fill=(18, 14, 12))
    d.rectangle([0, 5, W, 8], fill=GOLD)
    return panel


def draw_text_center(d: ImageDraw.ImageDraw, cx: int, y: int, text: str, fnt, fill,
                     stroke=0, stroke_fill=(0, 0, 0)):
    bbox = d.textbbox((0, 0), text, font=fnt, stroke_width=stroke)
    w = bbox[2] - bbox[0]
    d.text((cx - w / 2 - bbox[0], y), text, font=fnt, fill=fill,
           stroke_width=stroke, stroke_fill=stroke_fill)
    return bbox[3] - bbox[1]


def cta_layer(text: str) -> Image.Image:
    layer = Image.new("RGBA", (W, H - SPLIT), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    fnt = font(FONT_BOLD, 38)
    draw_text_center(d, W // 2, (H - SPLIT) - 110, text, fnt, GOLD_LIGHT,
                     stroke=2, stroke_fill=(30, 20, 10))
    return layer


def header_layer(left_badge: str, right_badge: str, title: list[str]) -> Image.Image:
    layer = Image.new("RGBA", (W, SPLIT), (0, 0, 0, 0))
    # 위쪽 그라데이션
    grad = np.zeros((SPLIT, W, 4), np.uint8)
    gh = 520
    alpha = (np.clip(1 - np.arange(gh) / gh, 0, 1) ** 1.4 * 200).astype(np.uint8)
    grad[:gh, :, 3] = alpha[:, None]
    # 아래쪽(하단 패널 경계) 그라데이션
    bh = 160
    balpha = (np.clip(np.arange(bh) / bh, 0, 1) ** 1.6 * 170).astype(np.uint8)
    grad[SPLIT - bh:, :, 3] = balpha[:, None]
    layer = Image.fromarray(grad, "RGBA")
    d = ImageDraw.Draw(layer)

    # 좌상단 배지
    bf = font(FONT_BLACK, 36)
    tb = d.textbbox((0, 0), left_badge, font=bf)
    bw, bh2 = tb[2] - tb[0] + 56, 64
    x0, y0 = 40, 48
    d.rounded_rectangle([x0, y0, x0 + bw, y0 + bh2], radius=14, fill=GOLD, outline=(120, 84, 30), width=3)
    d.text((x0 + 28 - tb[0], y0 + (bh2 - (tb[3] - tb[1])) / 2 - tb[1]), left_badge, font=bf, fill=(40, 24, 10))

    # 우상단 배지
    rf = font(FONT_BOLD, 30)
    tb = d.textbbox((0, 0), right_badge, font=rf)
    rw = tb[2] - tb[0] + 48
    x1 = W - 40
    d.rounded_rectangle([x1 - rw, y0 + 4, x1, y0 + 60], radius=28, fill=(0, 0, 0, 150),
                        outline=GOLD_LIGHT + (230,), width=2)
    d.text((x1 - rw + 24 - tb[0], y0 + 4 + (56 - (tb[3] - tb[1])) / 2 - tb[1]), right_badge,
           font=rf, fill=WHITE)

    # 2줄 제목
    tf = font(FONT_BLACK, 80)
    y = 158
    colors = [WHITE, YELLOW]
    for i, line in enumerate(title[:2]):
        draw_text_center(d, W // 2, y, line, tf, colors[i % 2], stroke=7, stroke_fill=(0, 0, 0))
        y += 104
    return layer


def subtitle_box(lines: list[str]) -> Image.Image:
    bw, bh = 960, 300
    pad = 24
    img = Image.new("RGBA", (bw + pad * 2, bh + pad * 2), (0, 0, 0, 0))
    # 그림자
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([pad, pad + 10, pad + bw, pad + bh + 10], radius=28,
                                         fill=(0, 0, 0, 160))
    img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(12)))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([pad, pad, pad + bw, pad + bh], radius=28, fill=(14, 12, 11, 228),
                        outline=GOLD, width=4)
    d.rounded_rectangle([pad + 12, pad + 12, pad + bw - 12, pad + bh - 12], radius=20,
                        outline=(120, 92, 46, 200), width=2)

    sizes = [66, 64]
    # 너무 긴 줄은 자동 축소
    fills = [WHITE, YELLOW]
    heights = []
    fonts = []
    for i, line in enumerate(lines[:2]):
        s = sizes[i]
        while True:
            f = font(FONT_BLACK, s)
            tb = d.textbbox((0, 0), line, font=f, stroke_width=4)
            if tb[2] - tb[0] <= bw - 80 or s <= 40:
                break
            s -= 2
        fonts.append(f)
        heights.append(tb[3] - tb[1])
    gap = 28
    total = sum(heights) + gap * (len(heights) - 1)
    y = pad + (bh - total) / 2
    for i, line in enumerate(lines[:2]):
        tb = d.textbbox((0, 0), line, font=fonts[i], stroke_width=4)
        draw_text_center(d, (pad * 2 + bw) // 2, int(y - tb[1]), line, fonts[i], fills[i],
                         stroke=4, stroke_fill=(0, 0, 0))
        y += heights[i] + gap
    return img


def placeholder_image(idx: int, cut: Cut) -> Image.Image:
    """실사 클립이 없을 때 쓰는 교체 안내 화면 (영상 영역 크기의 1.1배)."""
    w, h = int(W * 1.1), int(SPLIT * 1.1)
    yy = np.linspace(0, 1, h)[:, None, None]
    xx = np.linspace(-1, 1, w)[None, :, None]
    c1 = np.array(cut.tint, np.float32)
    c2 = c1 * 0.25
    img = c2 + (c1 - c2) * (1 - yy) * (1 - 0.4 * xx ** 2)
    rng = np.random.default_rng(idx)
    img = img + rng.normal(0, 6, (h, w, 1))
    im = Image.fromarray(img.clip(0, 255).astype(np.uint8), "RGB")
    d = ImageDraw.Draw(im)
    cx = w // 2
    y = int(h * 0.50)
    draw_text_center(d, cx, y, f"컷 {idx} 실사 영상 자리", font(FONT_BLACK, 58), (255, 255, 255, 220),
                     stroke=3)
    y += 90
    draw_text_center(d, cx, y, f"media/cut{idx}.mp4 를 넣고 다시 실행", font(FONT_BOLD, 34),
                     (230, 220, 200), stroke=2)
    if cut.media_hint:
        y += 70
        draw_text_center(d, cx, y, cut.media_hint, font(FONT_BOLD, 34), GOLD_LIGHT, stroke=2)
    return im


# ---------------------------------------------------------------- media frames
def cover(im: Image.Image, w: int, h: int) -> Image.Image:
    s = max(w / im.width, h / im.height)
    im = im.resize((max(w, round(im.width * s)), max(h, round(im.height * s))), Image.LANCZOS)
    x = (im.width - w) // 2
    y = (im.height - h) // 2
    return im.crop((x, y, x + w, y + h))


class MediaSource:
    def __init__(self, idx: int, cut: Cut, nframes: int):
        self.cut = cut
        self.n = max(1, nframes)
        self.proc = None
        self.still = None
        self.last = None
        if cut.media and cut.media.suffix.lower() in VIDEO_EXT:
            vf = (f"scale={W}:{SPLIT}:force_original_aspect_ratio=increase,"
                  f"crop={W}:{SPLIT},fps={FPS}")
            self.proc = subprocess.Popen(
                ["ffmpeg", "-v", "error", "-stream_loop", "-1", "-i", str(cut.media),
                 "-vf", vf, "-frames:v", str(self.n), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                stdout=subprocess.PIPE)
        else:
            if cut.media:
                base = Image.open(cut.media).convert("RGB")
            else:
                base = placeholder_image(idx, cut)
            self.still = cover(base, int(W * 1.1), int(SPLIT * 1.1))

    def frame(self, i: int) -> Image.Image:
        if self.proc is not None:
            buf = self.proc.stdout.read(W * SPLIT * 3)
            if len(buf) == W * SPLIT * 3:
                self.last = Image.frombytes("RGB", (W, SPLIT), buf)
            if self.last is None:
                self.last = Image.new("RGB", (W, SPLIT))
            return self.last
        t = i / max(1, self.n - 1)
        t = 0.5 - 0.5 * math.cos(math.pi * t)  # ease in-out
        z0, z1 = self.cut.zoom
        z = z0 + (z1 - z0) * t
        sw, sh = self.still.size
        # 잘라낼 영역: 기준(1.1배 이미지 안의 W x SPLIT)을 z배 확대
        bw, bh = sw / 1.1, sh / 1.1
        cw, ch = bw / z, bh / z
        x = (sw - cw) / 2
        y = (sh - ch) / 2
        return self.still.resize((W, SPLIT), Image.BICUBIC, box=(x, y, x + cw, y + ch))

    def close(self):
        if self.proc is not None:
            self.proc.stdout.close()
            self.proc.wait()


# ---------------------------------------------------------------- render
def ease_out(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 3


def place_box(canvas: Image.Image, box: Image.Image, scale: float, alpha: float, cy: int):
    if alpha <= 0.01:
        return
    b = box
    if abs(scale - 1) > 1e-3:
        b = box.resize((max(1, int(box.width * scale)), max(1, int(box.height * scale))), Image.BICUBIC)
    if alpha < 0.999:
        a = b.getchannel("A").point(lambda v: int(v * alpha))
        b = b.copy()
        b.putalpha(a)
    canvas.alpha_composite(b, (int((W - b.width) / 2), int(cy - b.height / 2)))


def build(project: dict, base: Path, out: Path, keep_temp: bool = False):
    tmp = Path(tempfile.mkdtemp(prefix="yadam_"))
    try:
        voice = project.get("voice", "ko-KR-InJoonNeural")
        rate = project.get("rate", "+0%")
        pad_after = float(project.get("pad_after", 0.45))
        cuts = [Cut(narration=c["narration"], boxes=c["boxes"], media_hint=c.get("media_hint", ""),
                    zoom=tuple(c.get("zoom", (1.0, 1.05))), tint=tuple(c.get("tint", (60, 50, 40))))
                for c in project["cuts"]]

        # 미디어 찾기
        mdir = base / project.get("media_dir", "media")
        for i, c in enumerate(cuts, 1):
            for ext in VIDEO_EXT + IMAGE_EXT:
                p = mdir / f"cut{i}{ext}"
                if p.exists():
                    c.media = p
                    break
            print(f"컷 {i}: {'미디어 ' + c.media.name if c.media else '임시 화면 (media/cut%d.* 없음)' % i}")

        # 음성
        async def all_tts():
            for i, c in enumerate(cuts, 1):
                c.audio = tmp / f"n{i}.mp3"
                c.sentences = await _tts_one(c.narration, voice, rate, c.audio)
        asyncio.run(all_tts())

        t = 0.0
        for i, c in enumerate(cuts, 1):
            c.audio_dur = probe_duration(c.audio)
            c.start = t
            c.dur = round((c.audio_dur + pad_after) * FPS) / FPS
            if len(c.sentences) >= 2:
                c.switch = c.sentences[len(c.sentences) // 2][0] if len(c.sentences) > 2 else c.sentences[1][0]
                c.switch = max(c.switch - 0.15, 0.8)
            else:
                c.switch = c.audio_dur / 2
            t += c.dur
            print(f"컷 {i}: {c.start:5.2f}s ~ {c.start + c.dur:5.2f}s (전환 {c.switch:.2f}s)")
        total = t
        print(f"총 길이 {total:.2f}초")

        # 오디오 합치기
        audio = tmp / "narration.wav"
        inputs, filters = [], []
        for i, c in enumerate(cuts):
            inputs += ["-i", str(c.audio)]
            ms = int(c.start * 1000)
            filters.append(f"[{i}:a]aresample=48000,adelay={ms}|{ms}[a{i}]")
        mix = "".join(f"[a{i}]" for i in range(len(cuts)))
        filters.append(f"{mix}amix=inputs={len(cuts)}:normalize=0,apad,atrim=0:{total:.3f}[out]")
        cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(filters),
               "-map", "[out]", "-ac", "2", str(audio)]
        bgm = project.get("bgm")
        subprocess.run(cmd, check=True)
        if bgm and (base / bgm).exists():
            mixed = tmp / "mixed.wav"
            vol = float(project.get("bgm_volume", 0.1))
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(audio), "-stream_loop", "-1",
                            "-i", str(base / bgm), "-filter_complex",
                            f"[1:a]volume={vol},afade=t=out:st={max(0, total - 2):.2f}:d=2[b];"
                            f"[0:a][b]amix=inputs=2:normalize=0:duration=first[o]",
                            "-map", "[o]", str(mixed)], check=True)
            audio = mixed

        # 정적 레이어
        panel = wood_panel().convert("RGBA")
        panel.alpha_composite(cta_layer(project["cta"]))
        header = header_layer(project["badge_left"], project["badge_right"], project["title"])
        boxes = [[subtitle_box(b) for b in c.boxes] for c in cuts]
        box_cy = SPLIT + 30 + 210

        out.parent.mkdir(parents=True, exist_ok=True)
        enc = subprocess.Popen(
            ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
             "-r", str(FPS), "-i", "-", "-i", str(audio), "-map", "0:v", "-map", "1:a",
             "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out)],
            stdin=subprocess.PIPE)

        xfade = float(project.get("crossfade", 0.35))
        nfx = int(xfade * FPS)
        sources = []
        frame_counts = [round(c.dur * FPS) for c in cuts]
        for i, c in enumerate(cuts):
            sources.append(MediaSource(i + 1, c, frame_counts[i] + nfx))
        prev_tail = None
        for ci, c in enumerate(cuts):
            src = sources[ci]
            nf = frame_counts[ci]
            for fi in range(nf):
                ts = fi / FPS
                top = src.frame(fi)
                # 다음 컷과 교차 전환을 위해 이전 컷 꼬리 프레임 섞기
                if prev_tail is not None and fi < len(prev_tail):
                    a = (fi + 1) / (len(prev_tail) + 1)
                    top = Image.blend(prev_tail[fi], top, a)
                frame = Image.new("RGBA", (W, H))
                frame.paste(top, (0, 0))
                frame.alpha_composite(header, (0, 0))
                frame.paste(panel, (0, SPLIT))
                # 2단 자막 박스: 확대되며 등장 -> 축소되며 사라지고 다음 박스 등장
                b1, b2 = boxes[ci][0], boxes[ci][min(1, len(boxes[ci]) - 1)]
                d_in, d_out = 0.30, 0.22
                if ts < c.switch:
                    k = ease_out(ts / d_in)
                    place_box(frame, b1, 1.12 - 0.12 * k, k, box_cy)
                else:
                    tt = ts - c.switch
                    if tt < d_out:
                        k = tt / d_out
                        place_box(frame, b1, 1.0 - 0.18 * k, 1 - k, box_cy)
                    k = ease_out((tt - d_out * 0.6) / d_in)
                    if k > 0:
                        place_box(frame, b2, 1.12 - 0.12 * k, k, box_cy)
                # 마지막 컷 끝 페이드아웃
                if ci == len(cuts) - 1 and fi >= nf - 12:
                    a = (nf - fi) / 12
                    frame = Image.blend(Image.new("RGBA", (W, H), (0, 0, 0, 255)), frame, a)
                enc.stdin.write(frame.convert("RGB").tobytes())
            # 이 컷의 꼬리(전환용) 프레임 확보
            prev_tail = [src.frame(nf + k) for k in range(nfx)] if ci + 1 < len(cuts) else None
            src.close()
            print(f"  컷 {ci + 1} 렌더 완료")
        enc.stdin.close()
        if enc.wait() != 0:
            raise SystemExit("ffmpeg 인코딩 실패")

        # SRT
        srt = out.with_suffix(".srt")
        with open(srt, "w", encoding="utf-8") as f:
            n = 1
            for c in cuts:
                spans = [(c.start, c.start + c.switch, c.boxes[0]),
                         (c.start + c.switch, c.start + c.dur, c.boxes[-1])]
                for s, e, lines in spans:
                    f.write(f"{n}\n{_ts(s)} --> {_ts(e)}\n{' '.join(lines)}\n\n")
                    n += 1
        if keep_temp:
            shutil.copy(audio, out.with_name(out.stem + "_narration.wav"))
        print(f"완료: {out}\n자막: {srt}")
    finally:
        if not keep_temp:
            shutil.rmtree(tmp, ignore_errors=True)


def _ts(s: float) -> str:
    ms = int(round(s * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    sec, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"


def main(argv=None):
    ap = argparse.ArgumentParser(description="야담수첩 포맷 쇼츠 렌더러")
    ap.add_argument("project", help="project.json 경로")
    ap.add_argument("-o", "--output", help="출력 mp4 경로 (기본: 프로젝트 폴더/output/<폴더명>.mp4)")
    ap.add_argument("--keep-temp", action="store_true")
    a = ap.parse_args(argv)
    pj = Path(a.project).resolve()
    project = json.loads(pj.read_text(encoding="utf-8"))
    out = Path(a.output) if a.output else pj.parent / "output" / f"{pj.parent.name}.mp4"
    build(project, pj.parent, out, a.keep_temp)


if __name__ == "__main__":
    main()
