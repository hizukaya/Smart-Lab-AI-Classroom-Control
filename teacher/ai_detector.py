"""Free built-in multi-signal AI violation detector + optional local Ollama / free Gemini Vision escalation.

Supports process-based signatures, window title matching, network anomaly detection,
visual motion analysis, whitelist exam mode, and printable incident reporting.
"""

from __future__ import annotations

import base64
from collections import deque
import csv
from dataclasses import dataclass, field
import io
import json
from pathlib import Path
import re
import time
from typing import Any
import uuid

import aiohttp

from common.protocol import DATA_DIR
from common.win_capture import extract_frame_signature

EVIDENCE_DIR = DATA_DIR / "evidence"
AI_CONFIG_FILE = DATA_DIR / "ai_config.json"


def _keyword_matches(keyword: str, text: str) -> bool:
    """Match ASCII keywords with word boundaries to avoid false positives like 'bet' in 'beta' or 'line' in 'online'."""
    kw = keyword.strip().lower()
    if not kw or not text:
        return False
    if kw.isascii() and kw[0].isalnum() and kw[-1].isalnum():
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text))
    return kw in text


CATEGORY_RULES: dict[str, dict[str, Any]] = {
    "gaming": {
        "label_th": "เล่นเกมระหว่างเรียน",
        "base_score": 85,
        "process_names": [
            "robloxplayerbeta.exe", "valorant.exe", "valorant-win64-shipping.exe",
            "minecraft.exe", "javaw.exe", "genshinimpact.exe", "leagueclient.exe",
            "leagueclientux.exe", "cs2.exe", "csgo.exe", "dota2.exe", "overwatch.exe",
            "fortniteclient-win64-shipping.exe", "steam.exe", "epicgameslauncher.exe",
            "garena.exe", "rov.exe", "crossfire.exe", "pointblank.exe",
        ],
        "keywords": [
            "roblox", "valorant", "minecraft", "genshin", "steam", "epic games",
            "garena", "rov", "free fire", "pubg", "dota", "league of legends",
            "fortnite", "counter-strike", "cs2", "overwatch", "osu!", "honkai",
            "poki.com", "crazygames", "friv", "y8.com", "bloxd", "krunker",
            "slither.io", "paper.io", "agar.io", "surviv.io", "voxiom", "1v1.lol",
        ],
    },
    "ai_cheating": {
        "label_th": "ใช้ AI / เครื่องมือช่วยทำข้อสอบ",
        "base_score": 90,
        "exam_only": True,
        "process_names": [
            "cursor.exe", "chatgpt.exe", "blackbox.exe", "cheatengine-x86_64.exe",
            "cheatengine-i386.exe", "wemod.exe",
        ],
        "keywords": [
            "chatgpt", "openai", "claude", "gemini.google", "copilot", "perplexity",
            "deepseek", "poe.com", "quillbot", "brainly", "chegg", "quizlet",
            "blackbox.ai", "qanda", "photomath", "symbolab", "coursehero",
            "studocu", "socratic", "mathway", "cheatengine", "speedhack",
        ],
    },
    "social_video": {
        "label_th": "ดูคลิป / โซเชียลมีเดีย / บันเทิง",
        "base_score": 70,
        "process_names": [
            "discord.exe", "telegram.exe", "line.exe", "tiktok.exe", "spotify.exe",
        ],
        "keywords": [
            "youtube", "tiktok", "netflix", "twitch", "bilibili", "disney+",
            "iqiyi", "wetv", "viu", "facebook", "instagram", "twitter", "x.com",
            "discord", "line", "messenger", "shopee", "lazada", "anime", "ซีรีส์",
            "หนังออนไลน์", "ดูหนัง", "ฟังเพลง", "weverse", "soundcloud",
        ],
    },
    "bypass_risk": {
        "label_th": "พยายามเลี่ยงระบบ / ใช้ VPN / รีโมทระยะไกล",
        "base_score": 88,
        "process_names": [
            "psiphon3.exe", "warp.exe", "protonvpn.exe", "nordvpn.exe", "anydesk.exe",
            "teamviewer.exe", "ultraviewer.exe", "tor.exe", "v2ray.exe", "xray.exe",
            "clash.exe", "nekoray.exe", "hideman.exe", "openvpn.exe",
        ],
        "keywords": [
            "vpn", "psiphon", "warp", "protonvpn", "nordvpn", "anydesk",
            "teamviewer", "ultraviewer", "tor browser", "inprivate", "incognito",
            "ไม่ระบุตัวตน", "proxy", "task manager", "ตัวจัดการงาน", "cmd.exe",
            "powershell.exe", "regedit.exe", "v2ray", "clash for windows",
        ],
    },
    "gambling_nsfw": {
        "label_th": "เข้าเว็บไซต์ไม่เหมาะสม / พนันออนไลน์",
        "base_score": 96,
        "process_names": [],
        "keywords": [
            "slot", "สล็อต", "บาคาร่า", "baccarat", "casino", "คาสิโน", "แทงบอล",
            "พนัน", "หวย", "bet", "ufabet", "18+", "porn", "xxx", "onlyfans",
            "เว็บพนัน", "คาสิโนออนไลน์", "pgslot", "joker123", "sexybaccarat",
        ],
    },
}

PRESET_TEMPLATES: dict[str, dict[str, Any]] = {
    "games": {
        "name": "🎮 บล็อกเกมยอดฮิต",
        "description": "บล็อก Roblox, Valorant, Minecraft, Steam, Poki, Y8",
        "domains": [
            "roblox.com", "rbxcdn.com", "steampowered.com", "steamcommunity.com",
            "epicgames.com", "riotgames.com", "poki.com", "crazygames.com",
            "y8.com", "friv.com", "bloxd.io", "krunker.io",
        ],
    },
    "social": {
        "name": "💬 บล็อกโซเชียล & บันเทิง",
        "description": "บล็อก YouTube, TikTok, Facebook, Instagram, Discord, Netflix",
        "domains": [
            "youtube.com", "googlevideo.com", "tiktok.com", "facebook.com",
            "instagram.com", "x.com", "twitter.com", "discord.com",
            "netflix.com", "twitch.tv", "bilibili.tv",
        ],
    },
    "ai_exam": {
        "name": "🤖 บล็อก AI ช่วยทำข้อสอบ",
        "description": "บล็อก ChatGPT, Claude, Gemini, Copilot, DeepSeek, Quizlet, Brainly",
        "domains": [
            "chatgpt.com", "openai.com", "claude.ai", "gemini.google.com",
            "copilot.microsoft.com", "perplexity.ai", "deepseek.com", "poe.com",
            "brainly.in", "quizlet.com", "chegg.com", "quillbot.com",
        ],
    },
    "gambling": {
        "name": "🔞 บล็อกเว็บพนัน & ไม่เหมาะสม",
        "description": "บล็อกเว็บคาสิโน สล็อต แทงบอล และเนื้อหาผู้ใหญ่",
        "domains": [
            "ufabet.com", "bet365.com", "sbobet.com", "pgslot.com",
            "w88.com", "dafabet.com", "1xbet.com",
        ],
    },
    "classroom_whitelist": {
        "name": "🏫 อนุญาตเฉพาะห้องเรียน Google (Whitelist)",
        "description": "เปิดได้เฉพาะ Google Classroom, Google Forms, Google Docs",
        "domains": [
            "classroom.google.com", "docs.google.com", "forms.google.com",
            "drive.google.com", "accounts.google.com",
        ],
    },
}

DEFAULT_AI_CONFIG: dict[str, Any] = {
    "enabled": True,
    "mode": "normal",  # normal | exam | focus
    "sensitivity": "medium",  # low (75) | medium (60) | high (45)
    "custom_keywords": [],
    "whitelist_domains": [],  # For exam kiosk mode
    "auto_capture_evidence": True,
    "auto_warn": False,
    "auto_lock": False,
    "auto_block_internet": False,
    "vision_provider": "none",  # none | ollama | gemini
    "ollama_url": "http://localhost:11434",
    "ollama_model": "llava",
    "gemini_api_key": "",
    "gemini_model": "gemini-2.5-flash",
}


@dataclass
class _StudentBehaviorState:
    last_window: str = ""
    window_switches: deque[float] = field(default_factory=lambda: deque(maxlen=25))
    bw_history: deque[float] = field(default_factory=lambda: deque(maxlen=20))
    prev_pixels: bytes = b""
    motion_history: deque[float] = field(default_factory=lambda: deque(maxlen=8))
    last_alert_by_cat: dict[str, float] = field(default_factory=dict)
    risk_score: int = 0
    status_label: str = "ปกติ"
    status_level: str = "ok"  # ok | warn | danger
    reasons: list[str] = field(default_factory=list)


class AIViolationDetector:
    """Real-time free AI engine analyzing window titles, processes, network spikes, and visual motion."""

    def __init__(self) -> None:
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        self.config: dict[str, Any] = dict(DEFAULT_AI_CONFIG)
        self._load_config()
        self.states: dict[str, _StudentBehaviorState] = {}
        self.incidents: deque[dict[str, Any]] = deque(maxlen=300)

    def _load_config(self) -> None:
        if AI_CONFIG_FILE.exists():
            try:
                loaded = json.loads(AI_CONFIG_FILE.read_text(encoding="utf-8"))
                self.config.update(loaded)
            except Exception:
                pass

    def save_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        for k, v in updates.items():
            if k in DEFAULT_AI_CONFIG:
                self.config[k] = v
        try:
            AI_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
            AI_CONFIG_FILE.write_text(json.dumps(self.config, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        return self.get_public_config()

    def get_public_config(self) -> dict[str, Any]:
        cfg = dict(self.config)
        key = str(cfg.get("gemini_api_key", ""))
        cfg["has_gemini_key"] = bool(key)
        cfg["gemini_api_key_masked"] = (key[:6] + "..." + key[-4:]) if len(key) > 10 else ("***" if key else "")
        cfg["presets"] = PRESET_TEMPLATES
        return cfg

    def _threshold(self) -> int:
        sens = self.config.get("sensitivity", "medium")
        if sens == "high":
            return 45
        if sens == "low":
            return 75
        return 60

    def get_student_ai_status(self, client_id: str) -> dict[str, Any]:
        st = self.states.get(client_id)
        if not st:
            return {"risk_score": 0, "level": "ok", "label": "ปกติ", "reasons": []}
        return {
            "risk_score": st.risk_score,
            "level": st.status_level,
            "label": st.status_label,
            "reasons": st.reasons[:3],
        }

    def evaluate_telemetry(
        self,
        client_id: str,
        student_name: str,
        active_window: str,
        down_bps: float,
        up_bps: float,
        active_procs: list[str] | None,
        last_frame: bytes,
    ) -> dict[str, Any] | None:
        """Evaluate student telemetry & visual signals; returns a new incident dict if triggered."""
        st = self.states.setdefault(client_id, _StudentBehaviorState())
        if not self.config.get("enabled", True):
            st.risk_score = 0
            st.status_level = "ok"
            st.status_label = "ปิด AI ชั่วคราว"
            st.reasons = []
            return None

        now = time.time()
        mode = self.config.get("mode", "normal")
        threshold = self._threshold()

        if active_window and active_window != st.last_window:
            st.last_window = active_window
            st.window_switches.append(now)

        total_bps = float(down_bps or 0.0) + float(up_bps or 0.0)
        st.bw_history.append(total_bps)

        score = 0
        reasons: list[str] = []
        top_category = "behavior"

        win_low = (active_window or "").lower()
        procs_list = [p.lower().strip() for p in (active_procs or []) if p]
        procs_text = " ".join(procs_list)
        combined_text = f"{win_low} {procs_text}".strip()

        # 1. Process-Based Hard Signature Matching (highest fidelity)
        for cat_id, rule in CATEGORY_RULES.items():
            if rule.get("exam_only") and mode != "exam":
                continue
            matched_procs = [p for p in rule.get("process_names", []) if p.lower() in procs_list]
            if matched_procs:
                pts = min(100, rule["base_score"] + 10)
                if pts > score:
                    score = pts
                    top_category = cat_id
                reasons.append(f"{rule['label_th']} (พบโปรแกรม: {', '.join(matched_procs[:2])})")

        # 2. Intent & Keyword Classification (Window Titles & Hostnames)
        for cat_id, rule in CATEGORY_RULES.items():
            if rule.get("exam_only") and mode != "exam":
                continue
            matched = [kw for kw in rule["keywords"] if _keyword_matches(kw, combined_text)]
            if matched:
                pts = rule["base_score"]
                if mode == "exam":
                    pts = min(100, pts + 12)
                elif mode == "focus" and cat_id == "social_video":
                    pts = max(50, pts - 8)
                if pts > score:
                    score = pts
                    top_category = cat_id
                reasons.append(f"{rule['label_th']} (พบ: {', '.join(matched[:3])})")

        # 3. Exam Mode Whitelist Check (Allowlist Kiosk Mode)
        whitelist = [w.strip().lower() for w in self.config.get("whitelist_domains", []) if w.strip()]
        if mode == "exam" and whitelist and win_low:
            # If the student is in a browser and not inside an allowed domain
            is_browser = any(b in win_low for b in ("chrome", "edge", "firefox", "brave", "opera", "safari"))
            if is_browser:
                in_whitelist = any(wl in win_low for wl in whitelist)
                if not in_whitelist:
                    score = max(score, 88)
                    top_category = "ai_cheating"
                    reasons.append(f"เปิดเว็บไซต์นอกรายการที่อนุญาต ({win_low[:35]})")

        # 4. Custom Teacher Keywords
        custom_kws = [str(k).strip().lower() for k in self.config.get("custom_keywords", []) if str(k).strip()]
        matched_custom = [kw for kw in custom_kws if _keyword_matches(kw, combined_text)]
        if matched_custom:
            score = max(score, 88)
            top_category = "custom_rule"
            reasons.append(f"ตรงกับคำต้องห้ามที่ครูกำหนด ({', '.join(matched_custom[:3])})")

        # 5. Network Bandwidth Anomaly Signal
        if len(st.bw_history) >= 5:
            baseline = sum(list(st.bw_history)[:-1]) / max(1, len(st.bw_history) - 1)
            spike_limit = 350_000 if mode == "exam" else 900_000  # bytes/sec (~2.8 / 7.2 Mbps)
            if total_bps > spike_limit and total_bps > baseline * 2.5:
                add_pts = 38 if mode == "exam" else 28
                score = min(100, max(score, add_pts) + (15 if score > 0 else 0))
                reasons.append(f"ใช้อินเทอร์เน็ตพุ่งสูงผิดปกติ ({total_bps / 1024:.0f} KB/s)")
                if top_category == "behavior":
                    top_category = "bandwidth_spike"

        # 6. Exam Mode Rapid Window Switching Signal
        if mode == "exam":
            recent_switches = [t for t in st.window_switches if now - t <= 15.0]
            if len(recent_switches) >= 5:
                score = min(100, max(score, 65) + (15 if score > 0 else 0))
                reasons.append(f"สลับหน้าต่างบ่อยผิดปกติในโหมดสอบ ({len(recent_switches)} ครั้งใน 15 วิ)")
                if top_category == "behavior":
                    top_category = "exam_switch"

        # 7. Visual Screen Motion & Saturation AI Signal
        if last_frame:
            sig = extract_frame_signature(last_frame)
            px = sig.get("pixels")
            sat = float(sig.get("saturation", 0.0))
            if isinstance(px, (bytes, bytearray)) and px and st.prev_pixels and len(px) == len(st.prev_pixels):
                diff_sum = sum(abs(a - b) for a, b in zip(px, st.prev_pixels))
                motion = diff_sum / (len(px) * 255.0)
                st.motion_history.append(motion)
                avg_motion = sum(st.motion_history) / len(st.motion_history)
                if len(st.motion_history) >= 4 and avg_motion > 0.14 and sat > 0.34:
                    vis_pts = 52 if mode == "exam" else 36
                    score = min(100, max(score, vis_pts) + (15 if score > 0 else 0))
                    reasons.append("ตรวจพบภาพเคลื่อนไหวเร็ว/สีสดเต็มจอคล้ายวิดีโอหรือเกม")
            if isinstance(px, (bytes, bytearray)) and px:
                st.prev_pixels = bytes(px)

        st.risk_score = min(100, int(score))
        st.reasons = reasons

        if st.risk_score >= threshold:
            st.status_level = "danger"
            st.status_label = f"พบทำผิดกฎ ({st.risk_score}%)"
        elif st.risk_score >= max(30, threshold - 20):
            st.status_level = "warn"
            st.status_label = f"น่าสงสัย ({st.risk_score}%)"
        else:
            st.status_level = "ok"
            st.status_label = "ปกติ"

        # Trigger incident if above threshold & cooldown elapsed (30s per student+category)
        if st.risk_score >= threshold and reasons:
            last_t = st.last_alert_by_cat.get(top_category, 0.0)
            if (now - last_t) >= 30.0:
                st.last_alert_by_cat[top_category] = now
                inc_id = uuid.uuid4().hex[:10]
                evidence_file = ""
                if self.config.get("auto_capture_evidence", True) and last_frame:
                    ev_path = EVIDENCE_DIR / f"{inc_id}.jpg"
                    try:
                        ev_path.write_bytes(last_frame)
                        evidence_file = f"/api/ai/evidence/{inc_id}.jpg"
                    except Exception:
                        pass

                incident = {
                    "id": inc_id,
                    "timestamp": now,
                    "client_id": client_id,
                    "student_name": student_name,
                    "category": top_category,
                    "risk_score": st.risk_score,
                    "reason": " • ".join(reasons[:2]),
                    "active_window": active_window,
                    "evidence_url": evidence_file,
                    "status": "open",
                    "ai_note": "",
                }
                self.incidents.appendleft(incident)
                return incident
        return None

    def update_incident_status(self, incident_id: str, status: str) -> bool:
        for inc in self.incidents:
            if inc["id"] == incident_id:
                inc["status"] = status
                return True
        return False

    def clear_incidents(self) -> None:
        self.incidents.clear()

    def export_report_csv(self) -> str:
        """Export incident history as standard CSV format for Excel."""
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["Incident ID", "Timestamp (ISO)", "Time (Local)", "Student Name", "Client ID", "Risk Score (%)", "Category", "Reason", "Active Window", "Status", "Note"])
        for inc in self.incidents:
            t = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(inc["timestamp"]))
            iso_t = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(inc["timestamp"]))
            writer.writerow([
                inc["id"],
                iso_t,
                t,
                inc["student_name"],
                inc["client_id"],
                inc["risk_score"],
                inc["category"],
                inc["reason"],
                inc.get("active_window", ""),
                inc.get("status", ""),
                inc.get("ai_note", ""),
            ])
        return out.getvalue()

    def export_report_html(self, lab_name: str = "ห้องปฏิบัติการคอมพิวเตอร์") -> str:
        """Export clean printable HTML summary report suitable for school administration & parents."""
        total = len(self.incidents)
        open_count = sum(1 for i in self.incidents if i.get("status") == "open")
        resolved_count = total - open_count
        gen_time = time.strftime("%d/%m/%Y %H:%M:%S", time.localtime())

        rows_html = []
        for inc in self.incidents:
            t = time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(inc["timestamp"]))
            cat_label = CATEGORY_RULES.get(inc["category"], {}).get("label_th", inc["category"])
            thumb_html = (
                f'<a href="{inc["evidence_url"]}" target="_blank"><img src="{inc["evidence_url"]}" style="height:48px;border-radius:4px;" alt="thumb"/></a>'
                if inc.get("evidence_url") else '<span style="color:#94a3b8">-</span>'
            )
            badge_color = "#ef4444" if inc["risk_score"] >= 80 else "#f59e0b"
            status_text = "รอดำเนินการ" if inc.get("status") == "open" else "จัดการแล้ว"

            rows_html.append(f"""
            <tr>
              <td>{t}</td>
              <td><strong>{inc['student_name']}</strong> ({inc['client_id']})</td>
              <td><span style="background:{badge_color};color:white;padding:2px 8px;border-radius:12px;font-weight:bold;font-size:12px;">{inc['risk_score']}%</span></td>
              <td>{cat_label}</td>
              <td>{inc['reason']}</td>
              <td style="font-family:monospace;font-size:11px;">{inc.get('active_window', '-')[:45]}</td>
              <td style="text-align:center;">{thumb_html}</td>
              <td>{status_text}</td>
            </tr>
            """)

        body_rows = "\n".join(rows_html) if rows_html else '<tr><td colspan="8" style="text-align:center;padding:20px;color:#64748b;">ไม่มีประวัติการทำผิดกฎ</td></tr>'

        return f"""<!DOCTYPE html>
<html lang="th">
<head>
  <meta charset="UTF-8">
  <title>รายงานสรุปการตรวจจับพฤติกรรมห้องคอมพิวเตอร์ — Smart Lab AI</title>
  <style>
    body {{ font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; margin: 30px; color: #1e293b; background: #fff; }}
    h1 {{ color: #0284c7; margin-bottom: 4px; }}
    .sub {{ color: #64748b; font-size: 14px; margin-bottom: 24px; }}
    .stats-box {{ display: flex; gap: 20px; margin-bottom: 24px; }}
    .stat-card {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 14px 20px; min-width: 130px; }}
    .stat-card strong {{ display: block; font-size: 24px; color: #0f172a; }}
    .stat-card span {{ font-size: 12px; color: #64748b; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 13px; }}
    th, td {{ border: 1px solid #cbd5e1; padding: 8px 10px; text-align: left; vertical-align: middle; }}
    th {{ background: #f1f5f9; color: #334155; font-weight: 600; }}
    tr:nth-child(even) {{ background: #f8fafc; }}
    .print-btn {{ background: #0284c7; color: white; border: none; padding: 8px 18px; border-radius: 6px; font-weight: bold; cursor: pointer; }}
    @media print {{ .no-print {{ display: none; }} body {{ margin: 10mm; }} }}
  </style>
</head>
<body>
  <div class="no-print" style="float: right;">
    <button class="print-btn" onclick="window.print()">🖨️ พิมพ์รายงาน / บันทึกเป็น PDF</button>
  </div>
  <h1>Smart Lab AI — รายงานการตรวจจับพฤติกรรมผิดกฎ</h1>
  <div class="sub">สถานที่: {lab_name} • วันที่พิมพ์รายงาน: {gen_time}</div>

  <div class="stats-box">
    <div class="stat-card">
      <strong>{total}</strong>
      <span>เหตุการณ์ทั้งหมด</span>
    </div>
    <div class="stat-card">
      <strong style="color: #ef4444;">{open_count}</strong>
      <span>รอดำเนินการ</span>
    </div>
    <div class="stat-card">
      <strong style="color: #10b981;">{resolved_count}</strong>
      <span>จัดการเรียบร้อย</span>
    </div>
  </div>

  <table>
    <thead>
      <tr>
        <th>เวลา</th>
        <th>นักเรียน / เครื่อง</th>
        <th>ความเสี่ยง</th>
        <th>ประเภท</th>
        <th>สาเหตุที่ตรวจพบ</th>
        <th>หน้าต่างที่เปิด</th>
        <th>หลักฐาน</th>
        <th>สถานะ</th>
      </tr>
    </thead>
    <tbody>
      {body_rows}
    </tbody>
  </table>

  <div style="margin-top: 30px; font-size: 12px; color: #94a3b8; text-align: right;">
    ออกโดยระบบ Smart Lab Control AI Engine v2.1
  </div>
</body>
</html>
"""

    async def inspect_image_with_vision_ai(self, jpeg_bytes: bytes, context_hint: str = "") -> dict[str, Any]:
        """Optional free local Ollama or free Google Gemini Vision inspection of a student screenshot."""
        provider = self.config.get("vision_provider", "none")
        mode = self.config.get("mode", "normal")
        prompt = (
            f"คุณคือ AI ผู้ช่วยครูคุมห้องคอมพิวเตอร์ (โหมดปัจจุบัน: {mode}). "
            f"ช่วยวิเคราะห์ภาพหน้าจอนักเรียนนี้ว่ากำลังทำกิจกรรมที่เหมาะสมกับการเรียนหรือไม่ "
            f"(เช่น เล่นเกม, ดู YouTube/TikTok, แชท, ใช้ AI โกงข้อสอบ หรือตั้งใจเรียน/เขียนโค้ด). "
            f"บริบทเพิ่มเติม: {context_hint or '-'}\n"
            f"ตอบสั้นๆ เป็นภาษาไทยในรูปแบบ JSON เท่านั้น: "
            f'{{"violation": true/false, "risk_score": 0-100, "summary": "คำอธิบายสั้นๆ"}}'
        )
        b64_img = base64.b64encode(jpeg_bytes).decode("ascii")

        if provider == "ollama":
            url = str(self.config.get("ollama_url", "http://localhost:11434")).rstrip("/") + "/api/generate"
            model = str(self.config.get("ollama_model", "llava"))
            payload = {
                "model": model,
                "prompt": prompt,
                "images": [b64_img],
                "stream": False,
                "format": "json",
            }
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=35)) as resp:
                        if resp.status != 200:
                            return {"ok": False, "error": f"Ollama ตอบกลับ HTTP {resp.status}"}
                        data = await resp.json()
                        raw_text = data.get("response", "{}")
                        parsed = json.loads(raw_text)
                        return {"ok": True, "provider": f"Ollama ({model})", "result": parsed}
            except Exception as exc:
                return {"ok": False, "error": f"เชื่อมต่อ Ollama ไม่ได้: {exc}"}

        if provider == "gemini":
            api_key = str(self.config.get("gemini_api_key", "")).strip()
            if not api_key:
                return {"ok": False, "error": "ยังไม่ได้กรอก Gemini API Key"}
            model = str(self.config.get("gemini_model", "gemini-2.5-flash"))
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            payload = {
                "contents": [{
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": "image/jpeg", "data": b64_img}},
                    ]
                }],
                "generationConfig": {"responseMimeType": "application/json"},
            }
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                        if resp.status != 200:
                            txt = await resp.text()
                            return {"ok": False, "error": f"Gemini HTTP {resp.status}: {txt[:180]}"}
                        data = await resp.json()
                        text = data["candidates"][0]["content"]["parts"][0]["text"]
                        parsed = json.loads(text)
                        return {"ok": True, "provider": f"Gemini ({model})", "result": parsed}
            except Exception as exc:
                return {"ok": False, "error": f"เรียก Gemini Vision ไม่สำเร็จ: {exc}"}

        return {
            "ok": False,
            "error": "ยังไม่ได้เปิดใช้ External Vision AI (ระบบกำลังใช้ Free On-Device AI อัตโนมัติอยู่แล้ว สามารถเลือก Ollama ฟรี หรือ Gemini API Key ฟรี ได้ที่ตั้งค่า AI)",
        }
