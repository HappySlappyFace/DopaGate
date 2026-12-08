async function loadPopup() {
  const stored = await chrome.storage.local.get({ serverUrl: "http://127.0.0.1:8420", token: "" });
  document.getElementById("serverUrl").value = stored.serverUrl;
  if (stored.token) {
    try {
      const res = await fetch(`${stored.serverUrl}/api/v1/me`, {
        headers: { Authorization: `Bearer ${stored.token}` }
      });
      if (res.ok) {
        const me = await res.json();
        document.getElementById("status").textContent = `Connected · ${me.credits} credits · ${me.due_cards_count} due`;
      }
    } catch {
      document.getElementById("status").textContent = "Server unreachable";
    }
  }
}

document.getElementById("saveBtn").onclick = async () => {
  const serverUrl = document.getElementById("serverUrl").value.replace(/\/+$/, "");
  const username = document.getElementById("username").value;
  const password = document.getElementById("password").value;
  const res = await fetch(`${serverUrl}/api/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password })
  });
  if (!res.ok) {
    document.getElementById("status").textContent = "Auth failed";
    return;
  }
  const data = await res.json();
  await chrome.storage.local.set({ serverUrl, token: data.access_token });
  await chrome.runtime.sendMessage({ type: "SYNC_NOW" });
  await loadPopup();
};

loadPopup();
