const params = new URLSearchParams(location.search);
const targetUrl = params.get("target") || "https://example.com";
const pattern = params.get("pattern") || "";
const tierName = params.get("tier") || "Gated Tier";
const rate = params.get("rate") || "?";

let cfg = null;
let sprint = null;
let idx = 0;
let cardStart = 0;
let cardAnswered = false;

async function api(path, opts = {}) {
  const res = await fetch(`${cfg.serverUrl}${path}`, {
    ...opts,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${cfg.token}`,
      ...(opts.headers || {})
    }
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw data;
  return data;
}

async function init() {
  cfg = await chrome.storage.local.get(["serverUrl", "token", "deviceId"]);
  document.getElementById("title").textContent = `${pattern} is paused`;
  document.getElementById("pricing").textContent = `${tierName} · ${rate} credits/min (Reminder: Gaming Pass is only 15 cr for 90 min!)`;
  const me = await api("/api/v1/me");
  document.getElementById("meta").textContent = `Balance: ${me.credits} credits · Streak: ${me.streak_count}d`;
}

document.getElementById("unlockBtn").onclick = async () => {
  const errEl = document.getElementById("statusMsg");
  errEl.textContent = "";
  try {
    await api("/api/v1/leases/request", {
      method: "POST",
      body: JSON.stringify({ target: targetUrl, platform: "web", device_id: cfg.deviceId || "browser-ext", pass_type: "burst" })
    });
    await chrome.runtime.sendMessage({ type: "SYNC_NOW" });
    location.href = targetUrl;
  } catch (e) {
    errEl.textContent = e?.detail?.message || "Insufficient credits — complete a 2-min sprint below!";
  }
};

document.getElementById("sprintBtn").onclick = async () => {
  sprint = await api("/api/v1/sprints/start", {
    method: "POST",
    body: JSON.stringify({ device_id: cfg.deviceId || "browser-ext", count: 5 })
  });
  if (!sprint.cards.length) {
    const next = sprint.next_due_at ? ` Next card due ${new Date(sprint.next_due_at).toLocaleString()}.` : "";
    document.getElementById("statusMsg").textContent = `Nothing due right now.${next}`;
    return;
  }
  idx = 0;
  document.getElementById("sprintArea").classList.remove("hidden");
  renderCard();
};

function renderCard() {
  if (idx >= sprint.cards.length) {
    document.getElementById("sprintArea").classList.add("hidden");
    init();
    return;
  }
  const c = sprint.cards[idx];
  cardStart = Date.now();
  cardAnswered = false;
  document.getElementById("prog").textContent = `Card ${idx + 1} / ${sprint.cards.length}`;
  document.getElementById("question").textContent = c.question;
  const optsEl = document.getElementById("options");
  const recallEl = document.getElementById("recall");
  optsEl.innerHTML = "";

  if (c.card_type === "mcq" && c.options.length) {
    recallEl.classList.add("hidden");
    c.options.forEach((opt, i) => {
      const b = document.createElement("button");
      b.className = "opt";
      b.textContent = `${i + 1}. ${opt}`;
      b.onclick = () => submit(opt === c.answer ? 3 : 1, opt === c.answer);
      optsEl.appendChild(b);
    });
  } else {
    recallEl.classList.remove("hidden");
    document.getElementById("revealBtn").classList.remove("hidden");
    document.getElementById("ansArea").classList.add("hidden");
    document.getElementById("ansText").textContent = c.answer;
  }
}

document.getElementById("revealBtn").onclick = () => {
  document.getElementById("revealBtn").classList.add("hidden");
  document.getElementById("ansArea").classList.remove("hidden");
};

document.querySelectorAll("#ansArea button[data-r]").forEach((btn) => {
  btn.onclick = () => submit(Number(btn.dataset.r), btn.dataset.ok === "1");
});

async function submit(rating, isCorrect) {
  if (cardAnswered) return;
  cardAnswered = true;
  document.querySelectorAll("#options button, #ansArea button").forEach((b) => { b.disabled = true; });
  const c = sprint.cards[idx];
  await api(`/api/v1/sprints/${sprint.sprint_id}/answer`, {
    method: "POST",
    body: JSON.stringify({
      card_id: c.id,
      rating,
      is_correct: isCorrect,
      response_ms: Date.now() - cardStart,
      device_id: cfg.deviceId || "browser-ext"
    })
  });
  idx += 1;
  renderCard();
}

document.getElementById("slopBtn").onclick = async () => {
  const c = sprint.cards[idx];
  const res = await api(`/api/v1/cards/${c.id}/flag-slop?sprint_id=${sprint.sprint_id}`, { method: "POST" });
  if (res.replacement_card) sprint.cards[idx] = res.replacement_card;
  else idx += 1;
  renderCard();
};

init();
