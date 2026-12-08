const DEFAULT_CFG = {
  serverUrl: "http://127.0.0.1:8420",
  token: "",
  deviceId: "browser-ext",
  rules: [],
  leases: []
};

async function getCfg() {
  const stored = await chrome.storage.local.get(DEFAULT_CFG);
  return { ...DEFAULT_CFG, ...stored };
}

async function syncState() {
  const cfg = await getCfg();
  if (!cfg.token) return;
  const headers = { Authorization: `Bearer ${cfg.token}` };
  try {
    const [rulesRes, leasesRes] = await Promise.all([
      fetch(`${cfg.serverUrl}/api/v1/rules`, { headers }),
      fetch(`${cfg.serverUrl}/api/v1/leases/active`, { headers })
    ]);
    if (rulesRes.ok && leasesRes.ok) {
      const allRules = await rulesRes.json();
      const leasesData = await leasesRes.json();
      await chrome.storage.local.set({
        rules: allRules.filter((r) => r.platform === "web"),
        leases: leasesData.leases || []
      });
    }
  } catch (err) {
    console.warn("DopaGate sync skipped:", err);
  }
}

function matchRule(urlStr, rules) {
  let clean = urlStr.toLowerCase().replace(/^https?:\/\//, "").replace(/^www\./, "");
  const sorted = [...rules].sort((a, b) => b.pattern.length - a.pattern.length);
  for (const r of sorted) {
    const p = r.pattern.toLowerCase();
    const host = clean.split("/")[0];
    if (clean === p || clean.startsWith(`${p}/`) || clean.startsWith(`${p}?`) || (!p.includes("/") && host.endsWith(`.${p}`))) {
      return r;
    }
  }
  return null;
}

function hasActiveLease(pattern, leases) {
  const now = Date.now();
  return leases.some((l) => l.target_pattern === pattern && Date.parse(l.expires_at) > now);
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.alarms.create("dopagate_sync", { periodInMinutes: 1 });
  syncState();
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "dopagate_sync") syncState();
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg.type === "SYNC_NOW") {
    syncState().then(() => sendResponse({ ok: true }));
    return true;
  }
});

chrome.webNavigation.onBeforeNavigate.addListener(async (details) => {
  if (details.frameId !== 0) return;
  if (!details.url.startsWith("http")) return;

  const cfg = await getCfg();
  if (!cfg.token) return;

  const rule = matchRule(details.url, cfg.rules);
  if (!rule) return;
  if (hasActiveLease(rule.pattern, cfg.leases)) return;

  const gateUrl = chrome.runtime.getURL("gate.html") +
    `?target=${encodeURIComponent(details.url)}&pattern=${encodeURIComponent(rule.pattern)}&tier=${encodeURIComponent(rule.tier_name)}&rate=${rule.credits_per_minute}`;
  chrome.tabs.update(details.tabId, { url: gateUrl });
});
