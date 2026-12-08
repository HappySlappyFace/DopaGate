# DopaGate — Cross-Device Dopamine Tollbooth & Micro-Learning Engine

DopaGate puts **2-minute FSRS spaced-repetition sprints** directly in front of high-dopamine distractions across **2× Arch Linux (KDE Plasma)** machines and your **Google Pixel 8 Pro**, synced through one **Dockerized FastAPI backend**.

## Tiered Dopamine Pricing (Attention-Rebuilding Economy)

| Tier | Examples | Cost & Behavior |
| :--- | :--- | :--- |
| **Tier 1 — Cheap Dopamine** | Instagram, TikTok, Shorts, Reddit, X | **8 cr/min**, 8-min max burst, **1.5× escalating repeat tax** per hour |
| **Tier 2 — Mixed Media** | YouTube, Twitch, Hacker News | **2 cr/min**, 25-min burst |
| **Tier 3 — Sustained Attention** | Steam, Lutris, Heroic, Gamescope | **0.5 cr/min** or **15 cr for a 90-min interrupt-free Deep Gaming Pass** |

## Anti-Slop Content Rules

- Hard caps: Question ≤ 140 chars (≤ 2 lines), MCQ options ≤ 40 chars, Answer ≤ 60 chars.
- Collapsed `"Why?"` explanation (≤ 180 chars) — never forces a wall of text in your face.
- Rejects AI filler phrases automatically; every card has a **1-tap `Slop / Too Long` (`F`)** nuke button.
- Optional capped LLM generator (`LLM_ENABLED=false` by default, `MAX_AI_CARDS_PER_DAY=10`).
- Built-in Markdown (`Question :: Answer`) and Anki (`.apkg`) importers.

## 1. Run Backend in Docker

```bash
cp .env.example .env
docker compose up -d --build
```

Web UI & API: `http://127.0.0.1:8420` (default credentials: `hsf003` / `dopagate-local`).

## 2. Arch Linux + KDE Plasma Clients (×2)

```bash
sudo pacman -S --needed python-pyside6
./clients/arch-kde/install-arch.sh
```

Configure `~/.config/dopagate/config.json` with your Docker host IP (or Tailscale IP) and unique `device_id`.

## 3. Browser Extension (Firefox / Chromium MV3)

Load `clients/browser-extension/` as an unpacked extension (`chrome://extensions` or `about:debugging`), click the toolbar icon to sign in and sync rules.

## 4. Google Pixel 8 Pro (Kotlin 2.0 + Compose MVI + Room Offline Cache)

Open `clients/android/` in Android Studio (or build debug APK) and deploy via USB or wireless ADB:

```bash
cd clients/android
./deploy-pixel-adb.sh
```

Works offline with Room-cached FSRS cards and automatically replays queued sprint answers & lease spends on reconnect.
