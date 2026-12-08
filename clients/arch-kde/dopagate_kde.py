#!/usr/bin/env python3
"""
DopaGate Arch Linux + KDE Plasma Daemon & Always-On-Top Quiz Overlay.

- Monitors KDE session idle time via D-Bus (qdbus6/gdbus) so AFK time doesn't trigger nags.
- Watches /proc for Tier 1-3 apps (e.g., Steam, Lutris, Heroic, Gamescope).
- Pauses timed micro-sprints automatically whenever an interrupt-free Gaming Pass is active.
- Renders a keyboard-first always-on-top overlay (PySide6/PyQt6, with Tkinter fallback).
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

CONFIG_DIR = Path.home() / ".config" / "dopagate"
CONFIG_PATH = CONFIG_DIR / "config.json"

DEFAULT_CONFIG = {
    "server_url": "http://127.0.0.1:8420",
    "username": "hsf003",
    "password": "dopagate-local",
    "device_id": f"arch-{socket.gethostname()}",
    "sprint_interval_minutes": 45,
    "poll_seconds": 5,
    "idle_pause_seconds": 180,
}


def load_config() -> dict:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2))
        return dict(DEFAULT_CONFIG)
    cfg = json.loads(CONFIG_PATH.read_text())
    return {**DEFAULT_CONFIG, **cfg}


class DopaGateClient:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.base = cfg["server_url"].rstrip("/")
        self.token: str | None = None

    def _request(self, method: str, path: str, body: dict | None = None, retry_auth: bool = True) -> dict:
        if not self.token and path != "/api/v1/auth/login":
            self.login()
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            if exc.code == 401 and retry_auth and path != "/api/v1/auth/login":
                self.login()
                return self._request(method, path, body, retry_auth=False)
            raise RuntimeError(f"HTTP {exc.code}: {raw}") from exc

    def login(self) -> None:
        res = self._request(
            "POST",
            "/api/v1/auth/login",
            {"username": self.cfg["username"], "password": self.cfg["password"]},
            retry_auth=False,
        )
        self.token = res["access_token"]

    def me(self) -> dict:
        return self._request("GET", "/api/v1/me")

    def rules(self) -> list[dict]:
        return self._request("GET", "/api/v1/rules")

    def active_leases(self) -> list[dict]:
        return self._request("GET", "/api/v1/leases/active")["leases"]

    def request_lease(self, target: str, pass_type: str = "burst") -> dict:
        return self._request(
            "POST",
            "/api/v1/leases/request",
            {
                "target": target,
                "platform": "arch_proc",
                "device_id": self.cfg["device_id"],
                "pass_type": pass_type,
            },
        )

    def start_sprint(self, count: int = 5) -> dict:
        return self._request(
            "POST",
            "/api/v1/sprints/start",
            {"device_id": self.cfg["device_id"], "count": count},
        )

    def submit_answer(self, sprint_id: int, card_id: int, rating: int, is_correct: bool, response_ms: int) -> dict:
        return self._request(
            "POST",
            f"/api/v1/sprints/{sprint_id}/answer",
            {
                "card_id": card_id,
                "rating": rating,
                "is_correct": is_correct,
                "response_ms": response_ms,
                "device_id": self.cfg["device_id"],
            },
        )

    def flag_slop(self, card_id: int, sprint_id: int) -> dict:
        return self._request("POST", f"/api/v1/cards/{card_id}/flag-slop?sprint_id={sprint_id}", {})


def get_kde_idle_seconds() -> int:
    """Query KDE ScreenSaver D-Bus for idle milliseconds."""
    for cmd in (
        ["qdbus6", "org.freedesktop.ScreenSaver", "/ScreenSaver", "GetSessionIdleTime"],
        ["qdbus", "org.freedesktop.ScreenSaver", "/ScreenSaver", "GetSessionIdleTime"],
    ):
        if shutil.which(cmd[0]):
            try:
                out = subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL, timeout=2).strip()
                return int(out) // 1000
            except Exception:
                pass
    return 0


def running_process_names() -> set[str]:
    names: set[str] = set()
    proc_dir = Path("/proc")
    for entry in proc_dir.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text().strip().lower()
            if comm:
                names.add(comm)
        except Exception:
            continue
    return names


def send_kde_notify(title: str, body: str) -> None:
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", "DopaGate", title, body])


def show_overlay_qt(client: DopaGateClient, reason: str, blocked_proc: str | None = None) -> None:
    """Launch a Qt6 always-on-top sprint/gate overlay (falls back to Tkinter if PySide6 missing)."""
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeySequence, QShortcut
        from PySide6.QtWidgets import (
            QApplication,
            QHBoxLayout,
            QLabel,
            QPushButton,
            QVBoxLayout,
            QWidget,
        )
    except ImportError:
        show_overlay_tk(client, reason, blocked_proc)
        return

    app = QApplication.instance() or QApplication(sys.argv)
    me = client.me()
    sprint = client.start_sprint(count=5)

    win = QWidget()
    win.setWindowTitle("DopaGate Sprint")
    win.setWindowFlags(Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.Dialog)
    win.setFixedWidth(620)
    win.setStyleSheet(
        """
        QWidget { background: #0d1117; color: #e6edf3; font-family: Inter, sans-serif; }
        QPushButton { background: #21262d; border: 1px solid #30363d; border-radius: 8px; padding: 10px 14px; font-weight: 600; text-align: left; }
        QPushButton:hover { border-color: #58a6ff; }
        """
    )

    layout = QVBoxLayout(win)
    layout.setContentsMargins(22, 20, 22, 20)
    layout.setSpacing(12)

    header = QLabel(f"⚡ {reason}  |  Credits: {me['credits']}  |  Streak: {me['streak_count']}d")
    header.setStyleSheet("color: #8b949e; font-size: 13px; font-weight: 600;")
    layout.addWidget(header)

    if blocked_proc and me["credits"] >= 15:
        pass_btn = QPushButton(f"🎮 Spend 15 cr → 90m Uninterrupted Pass for {blocked_proc}")
        pass_btn.setStyleSheet("background: #163322; border-color: #3fb950; color: #7ee787;")

        def buy_pass():
            client.request_lease(blocked_proc, pass_type="deep_pass")
            win.close()

        pass_btn.clicked.connect(buy_pass)
        layout.addWidget(pass_btn)

    q_label = QLabel()
    q_label.setWordWrap(True)
    q_label.setStyleSheet("font-size: 19px; font-weight: 700; margin: 8px 0;")
    layout.addWidget(q_label)

    ans_label = QLabel()
    ans_label.setWordWrap(True)
    ans_label.setStyleSheet("font-size: 16px; color: #3fb950; font-weight: 600;")
    ans_label.hide()
    layout.addWidget(ans_label)

    why_label = QLabel()
    why_label.setWordWrap(True)
    why_label.setStyleSheet("font-size: 13px; color: #8b949e;")
    why_label.hide()
    layout.addWidget(why_label)

    btn_box = QVBoxLayout()
    layout.addLayout(btn_box)

    footer = QHBoxLayout()
    slop_btn = QPushButton("🗑 Slop / Too Long (F)")
    slop_btn.setStyleSheet("background: #3d181a; border-color: #f85149; color: #ffa198;")
    why_btn = QPushButton("Why?")
    why_btn.hide()
    footer.addWidget(slop_btn)
    footer.addWidget(why_btn)
    layout.addLayout(footer)

    state = {"idx": 0, "started": time.monotonic()}

    def clear_buttons():
        while btn_box.count():
            item = btn_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def render():
        clear_buttons()
        ans_label.hide()
        why_label.hide()
        why_btn.hide()

        if state["idx"] >= len(sprint["cards"]):
            if blocked_proc:
                try:
                    client.request_lease(blocked_proc, pass_type="deep_pass")
                except Exception:
                    pass
            win.close()
            return

        card = sprint["cards"][state["idx"]]
        state["started"] = time.monotonic()
        q_label.setText(f"[{state['idx'] + 1}/{len(sprint['cards'])}] {card['question']}")
        why_label.setText(card.get("explanation", ""))

        if card["card_type"] == "mcq" and card["options"]:
            for i, opt in enumerate(card["options"]):
                b = QPushButton(f"{i + 1}. {opt}")
                b.clicked.connect(lambda _=False, chosen=opt: handle_answer(chosen == card["answer"], 3 if chosen == card["answer"] else 1))
                btn_box.addWidget(b)
        else:
            rev = QPushButton("Reveal Answer (Space)")
            rev.setStyleSheet("background: #1f6feb; border-color: #388bfd; text-align: center;")

            def reveal():
                rev.hide()
                ans_label.setText(f"Answer: {card['answer']}")
                ans_label.show()
                if card.get("explanation"):
                    why_btn.show()
                for label, rating, ok in [("1 Again", 1, False), ("2 Hard", 2, True), ("3 Good", 3, True), ("4 Easy", 4, True)]:
                    rb = QPushButton(label)
                    rb.clicked.connect(lambda _=False, r=rating, k=ok: handle_answer(k, r))
                    btn_box.addWidget(rb)

            rev.clicked.connect(reveal)
            btn_box.addWidget(rev)

    def handle_answer(is_correct: bool, rating: int):
        card = sprint["cards"][state["idx"]]
        ms = int((time.monotonic() - state["started"]) * 1000)
        res = client.submit_answer(sprint["sprint_id"], card["id"], rating, is_correct, ms)
        header.setText(f"⚡ {reason}  |  Credits: {res['new_balance']} (+{res['credits_awarded']})  |  Streak: {res['streak_count']}d")
        state["idx"] += 1
        render()

    def handle_slop():
        if state["idx"] >= len(sprint["cards"]):
            return
        card = sprint["cards"][state["idx"]]
        res = client.flag_slop(card["id"], sprint["sprint_id"])
        if res.get("replacement_card"):
            sprint["cards"][state["idx"]] = res["replacement_card"]
        else:
            state["idx"] += 1
        render()

    slop_btn.clicked.connect(handle_slop)
    why_btn.clicked.connect(lambda: why_label.setVisible(not why_label.isVisible()))
    QShortcut(QKeySequence("F"), win).activated.connect(handle_slop)

    render()
    win.show()
    app.exec()


def show_overlay_tk(client: DopaGateClient, reason: str, blocked_proc: str | None = None) -> None:
    """Fallback Tkinter overlay if PySide6 isn't installed yet."""
    import tkinter as tk

    sprint = client.start_sprint(count=5)
    root = tk.Tk()
    root.title("DopaGate Sprint")
    root.attributes("-topmost", True)
    root.configure(bg="#0d1117")
    root.geometry("580x380")

    q_var = tk.StringVar()
    lbl = tk.Label(root, textvariable=q_var, wraplength=540, fg="#e6edf3", bg="#0d1117", font=("Sans", 14, "bold"))
    lbl.pack(pady=18, padx=16)

    frame = tk.Frame(root, bg="#0d1117")
    frame.pack(fill="both", expand=True, padx=16)

    idx = [0]

    def step():
        for w in frame.winfo_children():
            w.destroy()
        if idx[0] >= len(sprint["cards"]):
            root.destroy()
            return
        c = sprint["cards"][idx[0]]
        q_var.set(f"{reason}\n\n[{idx[0] + 1}/{len(sprint['cards'])}] {c['question']}")
        if c["card_type"] == "mcq" and c["options"]:
            for opt in c["options"]:
                tk.Button(
                    frame,
                    text=opt,
                    command=lambda o=opt: (
                        client.submit_answer(sprint["sprint_id"], c["id"], 3 if o == c["answer"] else 1, o == c["answer"], 2500),
                        idx.__setitem__(0, idx[0] + 1),
                        step(),
                    ),
                ).pack(fill="x", pady=3)
        else:
            tk.Label(frame, text=f"Answer: {c['answer']}", fg="#3fb950", bg="#0d1117").pack(pady=8)
            tk.Button(
                frame,
                text="Got it -> Next",
                command=lambda: (
                    client.submit_answer(sprint["sprint_id"], c["id"], 3, True, 2500),
                    idx.__setitem__(0, idx[0] + 1),
                    step(),
                ),
            ).pack(pady=6)

    step()
    root.mainloop()


def run_daemon() -> None:
    cfg = load_config()
    client = DopaGateClient(cfg)
    last_sprint_ts = time.monotonic()
    interval_sec = cfg["sprint_interval_minutes"] * 60
    alerted_procs: dict[str, float] = {}

    print(f"[DopaGate KDE] Connected target: {cfg['server_url']} as {cfg['device_id']}")

    while True:
        try:
            idle_s = get_kde_idle_seconds()
            leases = client.active_leases()
            rules = [r for r in client.rules() if r["platform"] == "arch_proc"]
            procs = running_process_names()

            interrupt_free_active = any(l.get("interrupt_free") for l in leases)
            active_patterns = {l["target_pattern"].lower() for l in leases}

            # 1. Check gated desktop apps / games
            for rule in rules:
                pat = rule["pattern"].lower()
                if any(pat == p or pat in p for p in procs) and pat not in active_patterns:
                    now = time.monotonic()
                    if now - alerted_procs.get(pat, 0) > 60:
                        alerted_procs[pat] = now
                        send_kde_notify("DopaGate Tollbooth", f"Unlock {rule['label']} with a 2-min sprint or Gaming Pass.")
                        show_overlay_qt(client, f"Unlock {rule['label']}", blocked_proc=pat)
                        last_sprint_ts = time.monotonic()

            # 2. Periodic micro-sprint (paused while gaming pass active or user is idle)
            if not interrupt_free_active and idle_s < cfg["idle_pause_seconds"]:
                if time.monotonic() - last_sprint_ts >= interval_sec:
                    show_overlay_qt(client, "Scheduled 2-Minute Micro-Sprint")
                    last_sprint_ts = time.monotonic()
        except Exception as exc:
            print(f"[DopaGate KDE] Sync/poll warning: {exc}", file=sys.stderr)

        time.sleep(cfg["poll_seconds"])


if __name__ == "__main__":
    if "--sprint-now" in sys.argv:
        c = DopaGateClient(load_config())
        show_overlay_qt(c, "Manual 2-Minute Sprint")
    else:
        run_daemon()
