"use strict";

(function () {
  const $ = (id) => document.getElementById(id);
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const form = $("make-form");
  const STORAGE_KEY = "shorts-current-job";
  let pollTimer = null;
  let startedAt = null;

  const SAMPLE = [
    "하루에 물 여덟 잔, 꼭 마셔야 할까요? 사실 정답은 사람마다 다릅니다.",
    "",
    "우리가 먹는 음식에도 수분이 꽤 많이 들어 있어요. 키와 운동량, 날씨에 따라 필요한 양도 달라집니다.",
    "",
    "그래도 물이 *조금만 부족해도* 집중력이 떨어지고 쉽게 피곤해질 수 있어요.",
    "",
    "가장 쉬운 확인법은 소변 색입니다. *연한 노란색*이면 충분하고, 진하면 물이 더 필요하다는 신호예요.",
    "",
    "목마를 때 참지 말고, 아침에 일어나서 *물 한 잔*부터 시작해 보세요. 도움이 됐다면 구독과 좋아요 부탁드려요!",
  ].join("\n");

  // ---------- 화면 전환 ----------
  function show(which) {
    form.classList.toggle("hidden", which !== "form");
    $("progress-card").classList.toggle("hidden", which !== "progress");
    $("result-card").classList.toggle("hidden", which !== "result");
    $("error-card").classList.toggle("hidden", which !== "error");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function formError(msg) {
    const el = $("form-error");
    el.textContent = msg || "";
    el.classList.toggle("hidden", !msg);
    if (msg) el.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  // ---------- 글자 수 안내 ----------
  function updateCount() {
    const text = $("script").value.replace(/^\s*#.*$/gm, "");
    const chars = text.replace(/[\s*]/g, "").length;
    const dur = form.querySelector('input[name="duration"]:checked');
    const min = +dur.dataset.min, max = +dur.dataset.max;
    $("char-count").textContent = chars + "자";
    const advice = $("char-advice");
    if (!chars) advice.textContent = `권장 ${min}~${max}자`;
    else if (chars < min) advice.textContent = `짧아요 · 권장 ${min}~${max}자`;
    else if (chars > max) advice.textContent = `길어요 · 권장 ${min}~${max}자`;
    else advice.textContent = `딱 좋아요 👍`;
  }
  $("script").addEventListener("input", updateCount);
  form.querySelectorAll('input[name="duration"]').forEach((r) => r.addEventListener("change", updateCount));
  $("sample-btn").addEventListener("click", () => {
    if ($("script").value.trim() && !confirm("지금 쓴 대본을 예시로 바꿀까요?")) return;
    $("script").value = SAMPLE;
    updateCount();
  });

  // 대본 임시 저장 (실수로 페이지를 닫아도 남도록)
  const DRAFT_KEY = "shorts-draft";
  $("script").value = localStorage.getItem(DRAFT_KEY) || "";
  $("script").addEventListener("input", () => localStorage.setItem(DRAFT_KEY, $("script").value));
  updateCount();

  // ---------- 주제로 대본 만들기 (Gemini 무료 API) ----------
  const aiBtn = $("ai-btn");
  if (aiBtn) {
    const aiStatus = $("ai-status");
    const makeScript = async () => {
      const topic = $("ai-topic").value.trim();
      formError("");
      if (topic.length < 2) { aiStatus.textContent = "주제를 두 글자 이상 써 주세요."; $("ai-topic").focus(); return; }
      if ($("script").value.trim() && !confirm("지금 쓴 대본을 새 대본으로 바꿀까요?")) return;
      const data = new FormData();
      data.set("topic", topic);
      data.set("duration", form.querySelector('input[name="duration"]:checked').value);
      aiBtn.disabled = true;
      aiBtn.textContent = "만드는 중…";
      aiStatus.textContent = "AI가 대본을 쓰고 있어요. 보통 5~20초 걸립니다.";
      try {
        const r = await fetchJson("/api/script", { method: "POST", body: data, headers: { "X-CSRF-Token": csrf } });
        $("script").value = r.script;
        localStorage.setItem(DRAFT_KEY, r.script);
        if (r.title) $("title").value = r.title;
        if (r.image_topic && !$("topic").value.trim()) $("topic").value = r.image_topic;
        updateCount();
        aiStatus.textContent = "대본을 만들었어요. 읽어 보고 고친 뒤 아래에서 영상을 만드세요. (마음에 안 들면 다시 누르세요)";
        $("script").scrollIntoView({ behavior: "smooth", block: "center" });
      } catch (err) {
        if (err.message !== "login") aiStatus.textContent = err.message || "대본을 만들지 못했어요. 잠시 뒤 다시 시도해 주세요.";
      } finally {
        aiBtn.disabled = false;
        aiBtn.textContent = "✨ 대본 만들기";
      }
    };
    aiBtn.addEventListener("click", makeScript);
    $("ai-topic").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); makeScript(); } });
  }

  // ---------- 배경음악 ----------
  function updateBgm() {
    const v = form.querySelector('input[name="bgm"]:checked').value;
    $("bgm-upload").classList.toggle("hidden", v !== "upload");
  }
  form.querySelectorAll('input[name="bgm"]').forEach((r) => r.addEventListener("change", updateBgm));
  updateBgm();
  function updateVol() {
    const v = +$("bgm_volume").value;
    $("vol-label").textContent = v < 0.09 ? "작게" : v > 0.18 ? "크게" : "보통";
  }
  $("bgm_volume").addEventListener("input", updateVol);
  updateVol();

  // ---------- 영상 만들기 ----------
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    formError("");
    const script = $("script").value.trim();
    if (script.replace(/\s/g, "").length < 10) {
      formError("대본을 10자 이상 입력해 주세요.");
      return;
    }
    const data = new FormData(form);
    data.set("active_word", $("active_word").checked ? "1" : "0");
    if (data.get("bgm") !== "upload") data.delete("bgm_file");
    const btn = $("make-btn");
    btn.disabled = true;
    btn.textContent = "올리는 중…";

    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/jobs");
    xhr.setRequestHeader("X-CSRF-Token", csrf);
    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && ev.total > 200000) {
        btn.textContent = `올리는 중… ${Math.round((ev.loaded / ev.total) * 100)}%`;
      }
    };
    xhr.onload = () => {
      btn.disabled = false;
      btn.textContent = "🎬 영상 만들기";
      let body = {};
      try { body = JSON.parse(xhr.responseText); } catch (_) { /* 무시 */ }
      if (xhr.status === 202) {
        localStorage.setItem(STORAGE_KEY, body.id);
        startedAt = Date.now();
        renderProgress(body);
        show("progress");
        poll(body.id);
        loadRecent();
      } else if (xhr.status === 401) {
        location.href = "/login";
      } else {
        formError(body.error || "요청을 처리하지 못했습니다. 잠시 후 다시 시도해 주세요.");
      }
    };
    xhr.onerror = () => {
      btn.disabled = false;
      btn.textContent = "🎬 영상 만들기";
      formError("인터넷 연결을 확인한 뒤 다시 시도해 주세요.");
    };
    xhr.send(data);
  });

  // ---------- 진행 상황 ----------
  function renderProgress(job) {
    const pct = job.progress || 0;
    $("progress-bar").style.width = pct + "%";
    $("progress-pct").textContent = pct + "%";
    let msg = job.message || "";
    if (job.status === "queued" && job.queue_position > 0) {
      msg = `앞에 ${job.queue_position}개의 영상이 만들어지고 있어요. 차례를 기다리는 중…`;
    }
    $("progress-msg").textContent = msg;
    const base = startedAt || job.created * 1000;
    const sec = Math.max(0, Math.round((Date.now() - base) / 1000));
    $("elapsed").textContent = `${Math.floor(sec / 60)}분 ${sec % 60}초 지남`;
  }

  async function fetchJson(url, options) {
    const res = await fetch(url, Object.assign({ credentials: "same-origin" }, options || {}));
    if (res.status === 401) { location.href = "/login"; throw new Error("login"); }
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw Object.assign(new Error(body.error || "오류"), { status: res.status });
    return body;
  }

  function poll(id) {
    clearTimeout(pollTimer);
    let failures = 0;
    const tick = async () => {
      try {
        const job = await fetchJson(`/api/jobs/${id}`);
        failures = 0;
        if (job.status === "done") return showResult(job);
        if (job.status === "error") return showError(job.error);
        renderProgress(job);
      } catch (err) {
        if (err.status === 404) {
          localStorage.removeItem(STORAGE_KEY);
          return showError("작업 정보를 찾을 수 없습니다. 서버가 다시 시작되었을 수 있어요. 다시 만들어 주세요.");
        }
        failures += 1;
        $("progress-msg").textContent = "서버 연결을 다시 시도하는 중…";
        if (failures > 40) return showError("서버와 연결이 끊겼습니다. 잠시 후 페이지를 새로 고쳐 주세요.");
      }
      pollTimer = setTimeout(tick, 2500);
    };
    tick();
  }

  function showResult(job) {
    localStorage.removeItem(STORAGE_KEY);
    const r = job.result || {};
    const video = $("preview");
    video.src = `/media/${job.id}/video?t=${job.finished || ""}`;
    $("download-video").href = `/download/${job.id}/video`;
    $("download-thumb").href = `/download/${job.id}/thumbnail`;
    $("download-thumb").classList.toggle("hidden", !r.thumbnail);
    $("download-srt").href = `/download/${job.id}/srt`;
    $("download-srt").classList.toggle("hidden", !r.srt);
    $("result-info").textContent = `${r.duration}초 · 장면 ${r.scenes}개 · 1080×1920 세로 영상`;
    const notices = $("notices");
    notices.innerHTML = "";
    const items = (r.notices || []).slice();
    if (r.fallback_images) items.push(`사진을 찾지 못한 장면 ${r.fallback_images}개는 그라데이션 배경으로 대신했어요. (더 많은 설정 → 내 사진 쓰기로 바꿀 수 있어요)`);
    items.forEach((t) => { const li = document.createElement("li"); li.textContent = t; notices.appendChild(li); });
    $("credits-box").classList.toggle("hidden", !r.credits);
    $("credits").value = r.credits || "";
    show("result");
    loadRecent();
  }

  function showError(msg) {
    localStorage.removeItem(STORAGE_KEY);
    $("error-msg").textContent = msg || "알 수 없는 오류가 발생했습니다.";
    show("error");
    loadRecent();
  }

  $("again-btn").addEventListener("click", () => { $("preview").pause(); show("form"); });
  $("retry-btn").addEventListener("click", () => show("form"));
  $("copy-credits").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($("credits").value);
      $("copy-credits").textContent = "복사했어요 ✓";
    } catch (_) {
      $("credits").select();
      document.execCommand("copy");
      $("copy-credits").textContent = "복사했어요 ✓";
    }
  });

  // ---------- 최근 영상 ----------
  const STATUS = { queued: "대기 중", running: "만드는 중", done: "완성", error: "실패" };

  async function loadRecent() {
    let jobs = [];
    try { jobs = (await fetchJson("/api/jobs")).jobs; } catch (_) { return; }
    const list = $("recent");
    list.innerHTML = "";
    if (!jobs.length) {
      list.innerHTML = '<li class="muted">아직 없습니다.</li>';
      return;
    }
    jobs.forEach((job) => {
      const li = document.createElement("li");
      const title = document.createElement("div");
      title.className = "title";
      const badge = document.createElement("span");
      badge.className = `badge ${job.status}`;
      badge.textContent = STATUS[job.status] + (job.status === "running" ? ` ${job.progress}%` : "");
      title.appendChild(badge);
      title.appendChild(document.createTextNode(job.preview || "(대본)"));
      const meta = document.createElement("div");
      meta.className = "meta";
      const when = new Date(job.created * 1000).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
      meta.textContent = `${when} · ${job.duration_target}초 목표` + (job.downloaded ? " · 다운로드함" : "");
      li.appendChild(title);
      li.appendChild(meta);
      const actions = document.createElement("div");
      actions.className = "actions";
      if (job.status === "done") {
        actions.appendChild(button("보기", () => showResult(job)));
        const a = document.createElement("a");
        a.className = "btn"; a.href = `/download/${job.id}/video`; a.textContent = "다운로드";
        actions.appendChild(a);
      } else if (job.status === "queued" || job.status === "running") {
        actions.appendChild(button("진행 보기", () => { startedAt = null; renderProgress(job); show("progress"); poll(job.id); }));
      } else if (job.status === "error") {
        const p = document.createElement("div"); p.className = "meta"; p.textContent = job.error; li.appendChild(p);
      }
      if (job.status === "done" || job.status === "error") {
        actions.appendChild(button("삭제", async () => {
          if (!confirm("이 영상을 서버에서 지울까요?")) return;
          try { await fetchJson(`/api/jobs/${job.id}`, { method: "DELETE", headers: { "X-CSRF-Token": csrf } }); } catch (err) { alert(err.message); }
          loadRecent();
        }));
      }
      li.appendChild(actions);
      list.appendChild(li);
    });
  }

  function button(label, onClick) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "btn"; b.textContent = label;
    b.addEventListener("click", onClick);
    return b;
  }
  $("refresh-btn").addEventListener("click", loadRecent);

  // ---------- 다시 들어왔을 때 이어 보기 ----------
  const current = localStorage.getItem(STORAGE_KEY);
  if (current) { show("progress"); poll(current); }
  loadRecent();
})();
