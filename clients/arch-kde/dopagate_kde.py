#!/usr/bin/env python3
"""
DopaGate Arch Linux + KDE Plasma Daemon & Always-On-Top Quiz Overlay.

- Monitors KDE session idle time via D-Bus (qdbus6/gdbus) so AFK time doesn't trigger nags.
- Watches /proc for Tier 1-3 apps (e.g., Steam, Lutris, Heroic, Gamescope).
- Pauses timed micro-sprints automatically whenever an interrupt-free Gaming Pass is active.
- Renders a keyboard-first always-on-top overlay (PySide6/PyQt6, with Tkinter fallback).
"""

from __future__ import annotations

import atexit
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


def _ppid(pid: int) -> int | None:
    try:
        # Field 4 of /proc/<pid>/stat; split after ")" since comm may contain spaces.
        return int((Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[1])
    except Exception:
        return None


def gated_pids(pattern: str) -> set[int]:
    """PIDs of this user's processes matching pattern, plus all their descendants (Steam -> game)."""
    uid = os.getuid()
    roots: set[int] = set()
    parent: dict[int, int] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            if entry.stat().st_uid != uid:
                continue
            comm = (entry / "comm").read_text().strip().lower()
        except Exception:
            continue
        pp = _ppid(pid)
        if pp is not None:
            parent[pid] = pp
        if comm and (pattern == comm or pattern in comm):
            roots.add(pid)
    result = set(roots)
    changed = True
    while changed:
        changed = False
        for pid, pp in parent.items():
            if pp in result and pid not in result:
                result.add(pid)
                changed = True
    result.discard(os.getpid())
    return result


# pattern -> PIDs we SIGSTOPped. Always resumed on exit so a crash never leaves games frozen.
_frozen: dict[str, set[int]] = {}


def freeze(pattern: str) -> None:
    pids = gated_pids(pattern)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGSTOP)
        except (ProcessLookupError, PermissionError):
            pass
    _frozen.setdefault(pattern, set()).update(pids)


def thaw(pattern: str) -> None:
    for pid in _frozen.pop(pattern, set()):
        try:
            os.kill(pid, signal.SIGCONT)
        except (ProcessLookupError, PermissionError):
            pass


def thaw_all(*_args) -> None:
    for pattern in list(_frozen):
        thaw(pattern)


def send_kde_notify(title: str, body: str) -> None:
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", "DopaGate", title, body])


def show_overlay_qt(client: DopaGateClient, reason: str, rule: dict | None = None) -> bool:
    """Always-on-top sprint overlay. With a gated rule, offers an explicit paid unlock.

    Returns True if the user bought an unlock. Never spends credits without a click.
    """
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
        # A frozen game can only be unlocked from this overlay, so there is no degraded fallback.
        send_kde_notify("DopaGate", "PySide6 missing: sudo pacman -S python-pyside6")
        raise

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

    result = {"unlocked": False}
    unlock_cost = (rule or {}).get("pass_cost")

    def refresh_unlock(balance: float) -> None:
        if rule and unlock_cost is not None:
            pass_btn.setEnabled(balance >= unlock_cost)

    if rule:
        if unlock_cost is not None:
            text = f"Unlock {rule['label']} for {rule['pass_minutes']} min · {unlock_cost:g} credits"
        else:
            text = f"Unlock {rule['label']} (burst)"
        pass_btn = QPushButton(text)
        pass_btn.setStyleSheet("background: #163322; border-color: #3fb950; color: #7ee787;")
        unlock_msg = QLabel(f"{rule['label']} is paused until you unlock it.")
        unlock_msg.setStyleSheet("color: #8b949e; font-size: 13px;")

        def buy_pass():
            try:
                client.request_lease(rule["pattern"], pass_type="deep_pass" if unlock_cost is not None else "burst")
            except Exception as exc:
                unlock_msg.setText(f"Unlock failed: {exc}")
                return
            result["unlocked"] = True
            win.close()

        pass_btn.clicked.connect(buy_pass)
        layout.addWidget(pass_btn)
        layout.addWidget(unlock_msg)
        refresh_unlock(me["credits"])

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
    close_btn = QPushButton("Not now (Esc)")
    close_btn.clicked.connect(win.close)
    footer.addWidget(slop_btn)
    footer.addWidget(why_btn)
    footer.addWidget(close_btn)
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
            if not rule:
                win.close()
                return
            q_label.setText("Sprint done." if sprint["cards"] else "Nothing due right now.")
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
        if state["idx"] >= len(sprint["cards"]):
            return
        card = sprint["cards"][state["idx"]]
        ms = int((time.monotonic() - state["started"]) * 1000)
        res = client.submit_answer(sprint["sprint_id"], card["id"], rating, is_correct, ms)
        header.setText(f"⚡ {reason}  |  Credits: {res['new_balance']} (+{res['credits_awarded']})  |  Streak: {res['streak_count']}d")
        refresh_unlock(res["new_balance"])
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

    QShortcut(QKeySequence("Esc"), win).activated.connect(win.close)

    render()
    win.show()
    app.exec()
    return result["unlocked"]


def run_daemon() -> None:
    atexit.register(thaw_all)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # runs atexit -> thaw_all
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

            # 1. Gated desktop apps / games: frozen (SIGSTOP) until an unlock is active.
            #    Re-checked every poll, so an expired unlock re-freezes the game.
            for rule in rules:
                pat = rule["pattern"].lower()
                if pat in active_patterns:
                    thaw(pat)
                    continue
                if not any(pat == p or pat in p for p in procs):
                    continue
                freeze(pat)
                now = time.monotonic()
                if now - alerted_procs.get(pat, 0) > 60:
                    alerted_procs[pat] = now
                    send_kde_notify("DopaGate", f"{rule['label']} is paused. Do a sprint or unlock it.")
                    if show_overlay_qt(client, f"Unlock {rule['label']}", rule={**rule, "pattern": pat}):
                        thaw(pat)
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
