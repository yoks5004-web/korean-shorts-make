"""웹사이트 테스트: 로그인, 보안, 업로드 제한, 작업 실행, 미리보기·다운로드, 자동 정리."""

import io
import re
import shutil
import time

import pytest
from PIL import Image

from webapp import create_app
from webapp.jobs import JobManager, friendly_error
from webapp.pipeline import JobParams, Settings, UserError, validate

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 필요")
SCRIPT = ("하루에 물 여덟 잔, 꼭 마셔야 할까요? 사실 정답은 사람마다 다릅니다. "
          "음식에도 수분이 들어 있어요. 목마를 때 *물 한 잔*부터 시작해 보세요.")


def fake_runner(params, job_dir, settings, progress):
    progress(50, "만드는 중")
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "shorts.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 2000)
    return {"video": "shorts.mp4", "srt": None, "thumbnail": None, "duration": 30.0,
            "scenes": 3, "fallback_images": 0, "credits": "", "notices": []}


@pytest.fixture
def make_client(tmp_path, monkeypatch):
    def factory(password="secret-pw", runner=fake_runner, **env):
        monkeypatch.setenv("APP_PASSWORD", password)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        settings = Settings(tts_engine="silent", image_search=False, threads=2)
        manager = JobManager(tmp_path / "data", settings, runner=runner, max_queue=2)
        app = create_app({"TESTING": True, "START_WORKER": False, "JOB_MANAGER": manager})
        return app.test_client(), manager
    return factory


def csrf_of(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)


def login(client, password="secret-pw"):
    token = csrf_of(client)
    return client.post("/login", data={"password": password, "csrf_token": token})


def test_requires_login(make_client):
    client, _ = make_client()
    assert client.get("/").status_code == 302
    assert client.get("/api/jobs").status_code == 401
    assert "로그인" in client.get("/api/jobs").get_json()["error"]
    assert client.get("/healthz").get_json() == {"ok": True}


def test_wrong_password_then_lockout(make_client):
    client, _ = make_client()
    r = login(client, "wrong")
    assert r.status_code == 401 and "맞지 않습니다" in r.get_data(as_text=True)
    for _ in range(5):
        r = login(client, "wrong")
    assert "5분 뒤" in r.get_data(as_text=True)
    assert "5분 뒤" in login(client).get_data(as_text=True)  # 맞는 비밀번호도 잠시 막힘


def test_login_without_csrf_fails(make_client):
    client, _ = make_client()
    client.get("/login")
    r = client.post("/login", data={"password": "secret-pw"})
    assert r.status_code == 401 and "보안 확인" in r.get_data(as_text=True)


def test_missing_password_shows_setup_message(make_client, monkeypatch):
    client, _ = make_client(password="")
    r = client.get("/login")
    assert r.status_code == 503 and "APP_PASSWORD" in r.get_data(as_text=True)


def test_index_page_and_security_headers(make_client):
    client, _ = make_client()
    assert login(client).status_code == 302
    r = client.get("/")
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    for text in ("대본 입력", "30초", "45초", "60초", "여성", "남성", "배경음악", "영상 만들기"):
        assert text in html
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Frame-Options"] == "DENY"


def test_create_job_requires_csrf(make_client):
    client, _ = make_client()
    login(client)
    r = client.post("/api/jobs", data={"script": SCRIPT})
    assert r.status_code == 400 and "보안 확인" in r.get_json()["error"]


def test_full_job_flow_with_download(make_client):
    client, manager = make_client()
    login(client)
    token = csrf_of(client, "/")
    r = client.post("/api/jobs", headers={"X-CSRF-Token": token},
                    data={"script": SCRIPT, "duration": "30", "voice": "male", "bgm": "none"})
    assert r.status_code == 202, r.get_json()
    job_id = r.get_json()["id"]
    assert client.get(f"/api/jobs/{job_id}").get_json()["status"] == "queued"

    manager.run_job(manager.get(job_id))
    data = client.get(f"/api/jobs/{job_id}").get_json()
    assert data["status"] == "done" and data["progress"] == 100

    preview = client.get(f"/media/{job_id}/video", headers={"Range": "bytes=0-99"})
    assert preview.status_code == 206 and preview.mimetype == "video/mp4"
    dl = client.get(f"/download/{job_id}/video")
    assert dl.status_code == 200
    assert "attachment" in dl.headers["Content-Disposition"]
    assert ".mp4" in dl.headers["Content-Disposition"]
    assert manager.get(job_id).downloaded is not None
    assert client.get(f"/download/{job_id}/thumbnail").status_code == 404
    assert client.get("/download/nope/video").status_code == 404

    jobs = client.get("/api/jobs").get_json()["jobs"]
    assert [j["id"] for j in jobs] == [job_id]
    assert client.delete(f"/api/jobs/{job_id}", headers={"X-CSRF-Token": token}).get_json() == {"ok": True}
    assert not manager.job_dir(job_id).exists()


def test_validation_errors_are_korean(make_client):
    client, _ = make_client()
    login(client)
    token = csrf_of(client, "/")
    cases = [
        ({"script": "짧음"}, "너무 짧습니다"),
        ({"script": SCRIPT, "duration": "20"}, "30초, 45초, 60초"),
        ({"script": SCRIPT * 8, "duration": "30"}, "너무 깁니다"),
        ({"script": SCRIPT + " *닫히지 않음", "duration": "30"}, "짝이 맞지"),
        ({"script": SCRIPT, "bgm": "upload"}, "배경음악 파일"),
        ({"script": SCRIPT, "duration": "abc"}, "입력값"),
    ]
    for data, expected in cases:
        r = client.post("/api/jobs", headers={"X-CSRF-Token": token}, data=data)
        assert r.status_code == 400, data
        assert expected in r.get_json()["error"], (data, r.get_json())


def test_upload_limits(make_client):
    client, manager = make_client(MAX_UPLOAD_MB="1")
    login(client)
    token = csrf_of(client, "/")
    big = io.BytesIO(b"0" * (2 * 1024 * 1024))
    r = client.post("/api/jobs", headers={"X-CSRF-Token": token}, content_type="multipart/form-data",
                    data={"script": SCRIPT, "images": (big, "big.jpg")})
    assert r.status_code == 413 and "너무 큽니다" in r.get_json()["error"]

    r = client.post("/api/jobs", headers={"X-CSRF-Token": token}, content_type="multipart/form-data",
                    data={"script": SCRIPT, "images": (io.BytesIO(b"hello"), "a.exe")})
    assert r.status_code == 400 and "지원하지 않는" in r.get_json()["error"]

    r = client.post("/api/jobs", headers={"X-CSRF-Token": token}, content_type="multipart/form-data",
                    data={"script": SCRIPT, "images": (io.BytesIO(b"not really"), "fake.jpg")})
    assert r.status_code == 400 and "열 수 없습니다" in r.get_json()["error"]
    assert not any(manager.uploads_dir.iterdir())  # 실패하면 올린 파일을 지움

    img = io.BytesIO()
    Image.new("RGB", (900, 1600), "red").save(img, "PNG")
    img.seek(0)
    r = client.post("/api/jobs", headers={"X-CSRF-Token": token}, content_type="multipart/form-data",
                    data={"script": SCRIPT, "images": (img, "mine.png")})
    assert r.status_code == 202
    job = manager.get(r.get_json()["id"])
    assert len(job.params.image_paths) == 1 and job.params.image_paths[0].endswith(".jpg")


def test_queue_limit(make_client):
    client, _ = make_client()
    login(client)
    token = csrf_of(client, "/")
    for _ in range(2):
        assert client.post("/api/jobs", headers={"X-CSRF-Token": token},
                           data={"script": SCRIPT}).status_code == 202
    r = client.post("/api/jobs", headers={"X-CSRF-Token": token}, data={"script": SCRIPT})
    assert r.status_code == 400 and "많습니다" in r.get_json()["error"]


def test_failed_job_shows_friendly_error(make_client):
    def broken(params, job_dir, settings, progress):
        raise RuntimeError("edge TTS 음성 생성 실패: timeout")

    client, manager = make_client(runner=broken)
    login(client)
    token = csrf_of(client, "/")
    job_id = client.post("/api/jobs", headers={"X-CSRF-Token": token},
                         data={"script": SCRIPT}).get_json()["id"]
    manager.run_job(manager.get(job_id))
    data = client.get(f"/api/jobs/{job_id}").get_json()
    assert data["status"] == "error" and "AI 음성" in data["error"]


def test_cleanup_removes_downloaded_and_expired(tmp_path):
    m = JobManager(tmp_path, Settings(), runner=fake_runner, result_ttl=100, download_grace=10)
    a = m.submit(JobParams(script=SCRIPT))
    b = m.submit(JobParams(script=SCRIPT))
    m.max_queue = 5
    c = m.submit(JobParams(script=SCRIPT))
    for job in (a, b, c):
        m.run_job(job)
    now = time.time()
    m.mark_downloaded(a)
    a.downloaded = now - 20          # 다운로드 후 유예 시간 지남 → 삭제
    b.finished = now - 200           # 다운로드 안 했지만 보관 기간 지남 → 삭제
    assert sorted(m.cleanup(now)) == sorted([a.id, b.id])
    assert m.get(c.id) and m.job_dir(c.id).exists()  # 아직 보관
    assert not m.job_dir(a.id).exists()


def test_friendly_error_messages():
    from shorts_maker.ffmpeg import FFmpegError
    assert "합성" in friendly_error(FFmpegError("x"))
    assert friendly_error(UserError("그대로")) == "그대로"
    assert "알 수 없는" in friendly_error(KeyError("x"))


@needs_ffmpeg
def test_real_pipeline_end_to_end(tmp_path):
    """실제 FFmpeg로 30초 영상을 만듭니다 (무음 음성, 이미지 검색 끔)."""
    from shorts_maker import ffmpeg
    from webapp.pipeline import build_short
    steps = []
    script = SCRIPT + (" 아침에 일어나면 물을 마시는 습관을 들여 보세요. 몸이 훨씬 가벼워질 거예요."
                       " 커피나 차는 물을 대신하지 못한다는 말도 있지만, 사실 수분 보충에 도움이 됩니다."
                       " 다만 단 음료는 줄이는 것이 좋아요. 오늘부터 실천해 보세요.")
    result = build_short(JobParams(script=script, duration=30, bgm="calm", transition="random",
                                   title="물 *8잔*"),
                         tmp_path / "job", Settings(tts_engine="silent", image_search=False,
                                                    bgm_cache=tmp_path / "bgm"),
                         lambda p, m: steps.append(p))
    video = tmp_path / "job" / result["video"]
    assert abs(ffmpeg.duration(str(video)) - 30) < 0.6
    import subprocess
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height", "-of", "csv=p=0", str(video)],
                           capture_output=True, text=True).stdout.strip()
    assert probe == "1080,1920"
    assert result["thumbnail"] and result["srt"]
    assert steps[-1] >= 90


def test_validate_accepts_good_input():
    validate(JobParams(script=SCRIPT, duration=30))


# ---------- 주제로 대본 만들기 ----------

def test_script_ai_hidden_without_key(make_client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    client, _ = make_client()
    login(client)
    html = client.get("/").get_data(as_text=True)
    assert 'id="ai-btn"' not in html and "GEMINI_API_KEY" in html
    token = csrf_of(client, "/")
    r = client.post("/api/script", data={"topic": "물", "duration": "45"},
                    headers={"X-CSRF-Token": token})
    assert r.status_code == 400 and "꺼져" in r.get_json()["error"]


def test_script_ai_generates(make_client, monkeypatch):
    from shorts_maker import scriptgen
    client, _ = make_client(GEMINI_API_KEY="k")
    login(client)
    assert 'id="ai-btn"' in client.get("/").get_data(as_text=True)
    token = csrf_of(client, "/")
    assert client.post("/api/script", data={"topic": "물"}).status_code == 400  # CSRF 없음

    seen = {}

    def fake(topic, duration):
        seen.update(topic=topic, duration=duration)
        return scriptgen.GeneratedScript("제목", "첫 문장이에요.\n\n둘째 문장이에요.", "water", "m")
    monkeypatch.setattr(scriptgen, "generate_script", fake)
    r = client.post("/api/script", data={"topic": "하루 물 8잔", "duration": "30"},
                    headers={"X-CSRF-Token": token})
    assert r.status_code == 200
    assert r.get_json() == {"title": "제목", "script": "첫 문장이에요.\n\n둘째 문장이에요.",
                            "image_topic": "water", "model": "m"}
    assert seen == {"topic": "하루 물 8잔", "duration": 30}

    def failing(topic, duration):
        raise scriptgen.ScriptGenError("무료 사용 한도를 다 썼습니다.")
    monkeypatch.setattr(scriptgen, "generate_script", failing)
    r = client.post("/api/script", data={"topic": "물", "duration": "45"},
                    headers={"X-CSRF-Token": token})
    assert r.status_code == 400 and "한도" in r.get_json()["error"]
    r = client.post("/api/script", data={"topic": "물", "duration": "99"},
                    headers={"X-CSRF-Token": token})
    assert r.status_code == 400
