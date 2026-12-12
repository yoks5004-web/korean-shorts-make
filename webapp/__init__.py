"""갤럭시 스마트폰에서 쓰는 한국어 쇼츠 자동 제작 웹사이트 (Flask).

환경변수 (Render 대시보드의 Environment 에서 설정):
  APP_PASSWORD          접속 비밀번호 (필수)
  SECRET_KEY            로그인 유지용 비밀 값 (render.yaml이 자동 생성)
  MAX_UPLOAD_MB         한 번에 올릴 수 있는 파일 전체 크기 (기본 40)
  RESULT_TTL_HOURS      다운로드하지 않은 영상 보관 시간 (기본 24)
  DOWNLOAD_GRACE_MINUTES 다운로드 후 다시 받을 수 있는 시간 (기본 60)
  MAX_QUEUE             동시에 대기할 수 있는 작업 수 (기본 3)
  IMAGE_SEARCH          on/off, 무료 이미지 자동 검색 (기본 on)
  RENDER_QUALITY        fast/high (기본 fast, 무료 서버에서는 fast 권장)
  FFMPEG_THREADS        FFmpeg 스레드 수 (기본 2, 메모리가 부족하면 1)
  PEXELS_API_KEY, PIXABAY_API_KEY  (선택) 있으면 더 좋은 무료 사진 검색에 사용
  GEMINI_API_KEY        (선택) 있으면 주제만 넣고 대본 자동 생성 (무료 키: aistudio.google.com/apikey)
  DATA_DIR              작업 파일 폴더 (기본: 임시 폴더)
"""

from __future__ import annotations

import hmac
import logging
import os
import secrets
import tempfile
import time
from datetime import timedelta
from functools import wraps
from pathlib import Path

from flask import (Flask, abort, jsonify, redirect, render_template, request, send_file, session,
                   url_for)
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix

from shorts_maker import images, scriptgen
from shorts_maker.render import TRANSITIONS

from .jobs import JobManager
from .pipeline import (BGM_CHOICES, DURATIONS, VOICES, WEB_TRANSITIONS, JobParams, Settings,
                       UserError, recommended_chars, validate)

log = logging.getLogger(__name__)

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".ogg"}
MAX_IMAGES = 12
MAX_IMAGE_MB = 10
MAX_AUDIO_MB = 15
LOGIN_MAX_FAILS = 5
LOGIN_LOCK_SECONDS = 300


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "on", "yes")


def create_app(config: dict | None = None) -> Flask:
    app = Flask(__name__)
    config = config or {}
    secret = os.environ.get("SECRET_KEY")
    if not secret:
        log.warning("SECRET_KEY가 없어 임시 값을 씁니다. 서버가 다시 시작되면 다시 로그인해야 합니다.")
        secret = secrets.token_hex(32)
    max_mb = int(os.environ.get("MAX_UPLOAD_MB", "40"))
    app.config.update(
        SECRET_KEY=secret,
        MAX_CONTENT_LENGTH=max_mb * 1024 * 1024,
        MAX_UPLOAD_MB=max_mb,
        APP_PASSWORD=os.environ.get("APP_PASSWORD", ""),
        ALLOW_NO_PASSWORD=_env_bool("ALLOW_NO_PASSWORD", False),
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=_env_bool("SESSION_COOKIE_SECURE", bool(os.environ.get("RENDER"))),
        DATA_DIR=os.environ.get("DATA_DIR") or str(Path(tempfile.gettempdir()) / "korean-shorts-data"),
        START_WORKER=True,
    )
    app.config.update(config)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    settings = Settings(
        tts_engine=os.environ.get("TTS_ENGINE", "edge"),
        image_search=_env_bool("IMAGE_SEARCH", True),
        quality=os.environ.get("RENDER_QUALITY", "fast"),
        threads=int(os.environ.get("FFMPEG_THREADS", "2")),
    )
    manager = config.get("JOB_MANAGER") or JobManager(
        Path(app.config["DATA_DIR"]), settings,
        max_queue=int(os.environ.get("MAX_QUEUE", "3")),
        result_ttl=float(os.environ.get("RESULT_TTL_HOURS", "24")) * 3600,
        download_grace=float(os.environ.get("DOWNLOAD_GRACE_MINUTES", "60")) * 60,
    )
    app.extensions["jobs"] = manager
    if app.config["START_WORKER"]:
        manager.start()

    login_fails: dict[str, tuple[int, float]] = {}

    # ---------- 공통 ----------

    def password_configured() -> bool:
        return bool(app.config["APP_PASSWORD"]) or app.config["ALLOW_NO_PASSWORD"]

    def is_logged_in() -> bool:
        if not app.config["APP_PASSWORD"] and app.config["ALLOW_NO_PASSWORD"]:
            return True
        return session.get("auth") is True

    def csrf_token() -> str:
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    def check_csrf() -> None:
        sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
        if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
            raise UserError("보안 확인에 실패했습니다. 페이지를 새로 고친 뒤 다시 시도해 주세요.")

    def wants_json() -> bool:
        return request.path.startswith(("/api/", "/media/", "/download/"))

    def login_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not is_logged_in():
                if wants_json():
                    return jsonify(error="로그인이 필요합니다. 페이지를 새로 고쳐 다시 로그인해 주세요."), 401
                return redirect(url_for("login"))
            return fn(*args, **kwargs)
        return wrapper

    @app.context_processor
    def inject():
        return {"csrf_token": csrf_token}

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
            "style-src 'self'; script-src 'self'; frame-ancestors 'none'")
        return resp

    # ---------- 오류 안내 (한국어) ----------

    @app.errorhandler(UserError)
    def user_error(exc):
        if wants_json() or request.method == "POST":
            return jsonify(error=str(exc)), 400
        return render_template("message.html", title="안내", message=str(exc)), 400

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_exc):
        msg = (f"올린 파일이 너무 큽니다. 한 번에 최대 {app.config['MAX_UPLOAD_MB']}MB까지 올릴 수 있습니다. "
               "사진 수를 줄이거나 크기가 작은 사진을 골라 주세요.")
        return jsonify(error=msg), 413

    @app.errorhandler(HTTPException)
    def http_error(exc):
        messages = {404: "페이지나 파일을 찾을 수 없습니다. 이미 삭제되었을 수 있습니다.",
                    405: "잘못된 요청입니다.", 400: "요청을 처리할 수 없습니다."}
        msg = messages.get(exc.code, "요청을 처리하지 못했습니다.")
        if wants_json():
            return jsonify(error=msg), exc.code
        return render_template("message.html", title="안내", message=msg), exc.code

    @app.errorhandler(Exception)
    def server_error(exc):
        log.exception("처리되지 않은 오류")
        msg = "서버에서 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."
        if wants_json() or request.method == "POST":
            return jsonify(error=msg), 500
        return render_template("message.html", title="오류", message=msg), 500

    # ---------- 로그인 ----------

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not password_configured():
            return render_template("message.html", title="설정 필요", message=(
                "관리자가 접속 비밀번호를 아직 설정하지 않았습니다. "
                "Render 대시보드 → Environment 에서 APP_PASSWORD 값을 추가해 주세요.")), 503
        if is_logged_in():
            return redirect(url_for("index"))
        error = None
        if request.method == "POST":
            ip = request.remote_addr or "?"
            fails, since = login_fails.get(ip, (0, 0.0))
            if fails >= LOGIN_MAX_FAILS and time.time() - since < LOGIN_LOCK_SECONDS:
                error = "비밀번호를 여러 번 틀렸습니다. 5분 뒤 다시 시도해 주세요."
            else:
                if fails >= LOGIN_MAX_FAILS:
                    fails = 0
                try:
                    check_csrf()
                    ok = hmac.compare_digest(request.form.get("password", "").encode(),
                                             app.config["APP_PASSWORD"].encode())
                except UserError as exc:
                    ok, error = False, str(exc)
                if ok:
                    login_fails.pop(ip, None)
                    session.clear()
                    session.permanent = True
                    session["auth"] = True
                    return redirect(url_for("index"))
                if error is None:
                    login_fails[ip] = (fails + 1, time.time())
                    error = "비밀번호가 맞지 않습니다."
        return render_template("login.html", error=error), (401 if error else 200)

    @app.post("/logout")
    @login_required
    def logout():
        check_csrf()
        session.clear()
        return redirect(url_for("login"))

    # ---------- 화면 ----------

    @app.get("/")
    @login_required
    def index():
        return render_template(
            "index.html",
            durations=DURATIONS, voices=VOICES, bgm_choices=BGM_CHOICES,
            transitions=[(k, TRANSITIONS[k][1]) for k in WEB_TRANSITIONS],
            recommended={d: recommended_chars(d) for d in DURATIONS},
            max_upload_mb=app.config["MAX_UPLOAD_MB"], max_images=MAX_IMAGES,
            image_search=manager.settings.image_search,
            show_logout=bool(app.config["APP_PASSWORD"]),
            script_ai=script_ai_enabled(),
        )

    def script_ai_enabled() -> bool:
        return bool(os.environ.get("GEMINI_API_KEY", "").strip())

    @app.get("/healthz")
    def healthz():
        return jsonify(ok=True)

    # ---------- 작업 API ----------

    def _save_uploads(upload_dir: Path) -> tuple[list[str], str | None]:
        image_paths: list[str] = []
        files = [f for f in request.files.getlist("images") if f and f.filename]
        if len(files) > MAX_IMAGES:
            raise UserError(f"사진은 최대 {MAX_IMAGES}장까지 올릴 수 있습니다.")
        for i, f in enumerate(files, 1):
            if Path(f.filename).suffix.lower() not in IMAGE_EXTS:
                raise UserError(f"'{f.filename}'은(는) 지원하지 않는 사진 형식입니다. JPG, PNG, WEBP를 올려 주세요.")
            data = f.read(MAX_IMAGE_MB * 1024 * 1024 + 1)
            if len(data) > MAX_IMAGE_MB * 1024 * 1024:
                raise UserError(f"사진 한 장은 {MAX_IMAGE_MB}MB 이하여야 합니다: {f.filename}")
            try:
                image_paths.append(str(images.save_image_bytes(data, upload_dir / f"upload{i:02d}.jpg")))
            except ValueError as exc:
                raise UserError(f"'{f.filename}' 사진을 열 수 없습니다. 다른 사진을 골라 주세요.") from exc

        bgm_path = None
        audio = request.files.get("bgm_file")
        if audio and audio.filename and request.form.get("bgm") == "upload":
            ext = Path(audio.filename).suffix.lower()
            if ext not in AUDIO_EXTS:
                raise UserError("배경음악은 MP3, M4A, WAV, OGG 파일만 올릴 수 있습니다.")
            data = audio.read(MAX_AUDIO_MB * 1024 * 1024 + 1)
            if len(data) > MAX_AUDIO_MB * 1024 * 1024:
                raise UserError(f"배경음악 파일은 {MAX_AUDIO_MB}MB 이하여야 합니다.")
            path = upload_dir / f"bgm{ext}"
            path.write_bytes(data)
            from shorts_maker import ffmpeg
            try:
                if ffmpeg.duration(str(path)) <= 0:
                    raise ValueError
            except Exception as exc:
                raise UserError("배경음악 파일을 읽을 수 없습니다. 다른 파일을 올려 주세요.") from exc
            bgm_path = str(path)
        return image_paths, bgm_path

    @app.post("/api/script")
    @login_required
    def make_script():
        """주제로 대본 만들기 (Gemini 무료 API). 만든 대본은 화면에서 고친 뒤 영상으로 만듭니다."""
        check_csrf()
        if not script_ai_enabled():
            raise UserError("대본 자동 생성이 꺼져 있습니다. 관리자가 Render → Environment 에 "
                            "GEMINI_API_KEY 를 넣으면 켜집니다.")
        try:
            duration = int(request.form.get("duration", "45"))
        except ValueError as exc:
            raise UserError("영상 길이를 다시 선택해 주세요.") from exc
        if duration not in DURATIONS:
            raise UserError("영상 길이는 30초, 45초, 60초 중에서 골라 주세요.")
        try:
            result = scriptgen.generate_script(request.form.get("topic", ""), duration)
        except scriptgen.ScriptGenError as exc:
            raise UserError(str(exc)) from exc
        return jsonify(title=result.title, script=result.script,
                       image_topic=result.image_topic, model=result.model)

    @app.post("/api/jobs")
    @login_required
    def create_job():
        check_csrf()
        form = request.form
        try:
            duration = int(form.get("duration", "45"))
            volume = float(form.get("bgm_volume", "0.12"))
        except ValueError as exc:
            raise UserError("입력값을 다시 확인해 주세요.") from exc
        params = JobParams(
            script=form.get("script", ""),
            duration=duration,
            voice=form.get("voice", "female"),
            bgm=form.get("bgm", "calm"),
            bgm_volume=volume,
            transition=form.get("transition", "fade"),
            title=form.get("title", "").strip(),
            topic=form.get("topic", "").strip()[:40],
            active_word=form.get("active_word", "1") == "1",
        )
        if params.bgm == "upload":
            params.bgm_path = "pending"  # 파일 확인 전 기본 검사 통과용
        validate(params)
        job_id, upload_dir = manager.new_upload_dir()
        try:
            params.image_paths, params.bgm_path = _save_uploads(upload_dir)
            validate(params)
            job = manager.submit(params, job_id)
        except Exception:
            import shutil
            shutil.rmtree(upload_dir, ignore_errors=True)
            raise
        return jsonify(job.public(manager.position(job))), 202

    @app.get("/api/jobs")
    @login_required
    def list_jobs():
        return jsonify(jobs=[j.public(manager.position(j)) for j in manager.list()])

    @app.get("/api/jobs/<job_id>")
    @login_required
    def job_status(job_id):
        job = manager.get(job_id) or abort(404)
        return jsonify(job.public(manager.position(job)))

    @app.delete("/api/jobs/<job_id>")
    @login_required
    def delete_job(job_id):
        check_csrf()
        if not manager.delete(job_id):
            raise UserError("만드는 중인 영상은 지울 수 없습니다.")
        return jsonify(ok=True)

    # ---------- 미리보기·다운로드 ----------

    FILES = {"video": ("video", "video/mp4", "mp4"),
             "thumbnail": ("thumbnail", "image/jpeg", "jpg"),
             "srt": ("srt", "application/x-subrip", "srt")}

    def _result_file(job_id: str, kind: str):
        job = manager.get(job_id)
        if not job or job.status != "done" or kind not in FILES:
            abort(404)
        name = (job.result or {}).get(FILES[kind][0])
        path = manager.job_dir(job_id) / name if name else None
        if not path or not path.is_file():
            abort(404)
        return job, path

    @app.get("/media/<job_id>/<kind>")
    @login_required
    def media(job_id, kind):
        _, path = _result_file(job_id, kind)
        return send_file(path, mimetype=FILES[kind][1], conditional=True, max_age=0)

    @app.get("/download/<job_id>/<kind>")
    @login_required
    def download(job_id, kind):
        job, path = _result_file(job_id, kind)
        stamp = time.strftime("%Y%m%d_%H%M", time.localtime(job.created))
        if kind == "video":
            manager.mark_downloaded(job)
        suffix = "" if kind == "video" else f"_{kind}"
        return send_file(path, mimetype=FILES[kind][1], as_attachment=True, conditional=True,
                         download_name=f"shorts_{stamp}{suffix}.{FILES[kind][2]}", max_age=0)

    return app
