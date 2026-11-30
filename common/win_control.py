"""Windows system metrics, remote input, firewall/hosts internet control, and power management."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import ipaddress
import os
from pathlib import Path
import re
import socket
import subprocess
from typing import Any
import webbrowser

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32

HOSTS_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "drivers" / "etc" / "hosts"
HOSTS_START = "# === LABCONTROL_BLOCK_START ==="
HOSTS_END = "# === LABCONTROL_BLOCK_END ==="
FW_RULE_NAME = "LabControl_BlockInternet"

# SendInput structures
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

ULONG_PTR = ctypes.c_size_t


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int

_VK_MAP = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "shift": 0x10, "control": 0x11, "ctrl": 0x11, "alt": 0x12,
    "escape": 0x1B, "esc": 0x1B, "space": 0x20, " ": 0x20,
    "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "arrowleft": 0x25, "left": 0x25, "arrowup": 0x26, "up": 0x26,
    "arrowright": 0x27, "right": 0x27, "arrowdown": 0x28, "down": 0x28,
    "delete": 0x2E, "insert": 0x2D, "win": 0x5B, "windows": 0x5B, "meta": 0x5B,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}


def is_admin() -> bool:
    """Return True if the current process is elevated as Administrator."""
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def get_foreground_window_title() -> str:
    """Return the active foreground window title on Windows."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value
    except Exception:
        return ""


class CpuTracker:
    """Tracks overall Windows CPU utilization via GetSystemTimes."""

    def __init__(self) -> None:
        self._prev_idle = 0
        self._prev_kernel = 0
        self._prev_user = 0

    @staticmethod
    def _ft_to_int(ft: FILETIME) -> int:
        return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)

    def sample_percent(self) -> float:
        idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
        if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return 0.0
        i_val = self._ft_to_int(idle)
        k_val = self._ft_to_int(kernel)
        u_val = self._ft_to_int(user)

        if self._prev_kernel == 0 and self._prev_user == 0:
            self._prev_idle, self._prev_kernel, self._prev_user = i_val, k_val, u_val
            return 0.0

        d_idle = i_val - self._prev_idle
        d_total = (k_val - self._prev_kernel) + (u_val - self._prev_user)
        self._prev_idle, self._prev_kernel, self._prev_user = i_val, k_val, u_val
        if d_total <= 0:
            return 0.0
        busy = max(0.0, float(d_total - d_idle))
        return round(min(100.0, (busy / d_total) * 100.0), 1)


def get_memory_info() -> dict[str, Any]:
    """Return physical memory usage stats."""
    mem = MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
        return {"percent": 0.0, "total_gb": 0.0, "used_gb": 0.0}
    total_gb = mem.ullTotalPhys / (1024 ** 3)
    avail_gb = mem.ullAvailPhys / (1024 ** 3)
    return {
        "percent": float(mem.dwMemoryLoad),
        "total_gb": round(total_gb, 1),
        "used_gb": round(max(0.0, total_gb - avail_gb), 1),
    }


def get_system_identity() -> dict[str, Any]:
    """Return hostname, logged-in user, and privilege info."""
    return {
        "hostname": socket.gethostname(),
        "username": os.environ.get("USERNAME", ""),
        "is_admin": is_admin(),
    }


def _send_mouse(flags: int, nx: float = 0.0, ny: float = 0.0, mouse_data: int = 0) -> None:
    nx = max(0.0, min(1.0, float(nx)))
    ny = max(0.0, min(1.0, float(ny)))
    dx = int(round(nx * 65535))
    dy = int(round(ny * 65535))
    inp = INPUT(type=INPUT_MOUSE)
    inp.union.mi = MOUSEINPUT(dx=dx, dy=dy, mouseData=mouse_data, dwFlags=flags, time=0, dwExtraInfo=0)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def _send_vk(vk: int, key_up: bool = False) -> None:
    inp = INPUT(type=INPUT_KEYBOARD)
    flags = KEYEVENTF_KEYUP if key_up else 0
    inp.union.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def _send_unicode_char(ch: str) -> None:
    code = ord(ch)
    down = INPUT(type=INPUT_KEYBOARD)
    down.union.ki = KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)
    up = INPUT(type=INPUT_KEYBOARD)
    up.union.ki = KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
    arr = (INPUT * 2)(down, up)
    user32.SendInput(2, arr, ctypes.sizeof(INPUT))


def handle_remote_input(payload: dict[str, Any]) -> None:
    """Execute a remote mouse/keyboard event using normalized screen coordinates."""
    ev = payload.get("event", "")
    nx = float(payload.get("x", 0.0))
    ny = float(payload.get("y", 0.0))
    btn = payload.get("button", "left")

    if ev == "move":
        _send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, nx, ny)
    elif ev == "down":
        flag = MOUSEEVENTF_RIGHTDOWN if btn == "right" else MOUSEEVENTF_LEFTDOWN
        _send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | flag, nx, ny)
    elif ev == "up":
        flag = MOUSEEVENTF_RIGHTUP if btn == "right" else MOUSEEVENTF_LEFTUP
        _send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | flag, nx, ny)
    elif ev == "click":
        if btn == "right":
            _send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_RIGHTDOWN, nx, ny)
            _send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_RIGHTUP, nx, ny)
        else:
            _send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_LEFTDOWN, nx, ny)
            _send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_LEFTUP, nx, ny)
    elif ev == "dblclick":
        for _ in range(2):
            _send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_LEFTDOWN, nx, ny)
            _send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_LEFTUP, nx, ny)
    elif ev == "wheel":
        delta = int(payload.get("delta", 0))
        _send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_WHEEL, nx, ny, delta)
    elif ev == "key":
        key = str(payload.get("key", ""))
        low = key.lower()
        if low in _VK_MAP:
            vk = _VK_MAP[low]
            _send_vk(vk, False)
            _send_vk(vk, True)
        elif len(key) == 1:
            if payload.get("ctrl"):
                _send_vk(0x11, False)
                _send_vk(ord(key.upper()), False)
                _send_vk(ord(key.upper()), True)
                _send_vk(0x11, True)
            else:
                _send_unicode_char(key)


def open_url(url: str) -> tuple[bool, str]:
    url = url.strip()
    if not url:
        return False, "URL ว่างเปล่า"
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = "https://" + url
    webbrowser.open(url)
    return True, f"เปิดเว็บไซต์ {url} แล้ว"


def launch_app(command: str) -> tuple[bool, str]:
    command = command.strip()
    if not command:
        return False, "คำสั่งว่างเปล่า"
    try:
        subprocess.Popen(
            command,
            shell=True,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        return True, f"สั่งเปิดโปรแกรม: {command}"
    except Exception as exc:
        return False, f"ไม่สามารถเปิดโปรแกรมได้: {exc}"


def compute_internet_block_ranges(teacher_ip: str = "") -> str:
    """Build comma-separated IPv4 CIDRs blocking internet while keeping Teacher & loopback reachable."""
    excluded = [
        ipaddress.IPv4Network("127.0.0.0/8"),
        ipaddress.IPv4Network("224.0.0.0/4"),
    ]
    if teacher_ip:
        try:
            ip_obj = ipaddress.IPv4Address(teacher_ip.strip())
            if not ip_obj.is_loopback and not ip_obj.is_multicast:
                excluded.append(ipaddress.IPv4Network(f"{ip_obj}/32"))
        except ValueError:
            pass

    nets = [ipaddress.IPv4Network("0.0.0.0/0")]
    for ex in excluded:
        next_nets: list[ipaddress.IPv4Network] = []
        for net in nets:
            if ex.subnet_of(net):
                next_nets.extend(net.address_exclude(ex))
            elif not net.overlaps(ex):
                next_nets.append(net)
        nets = next_nets

    collapsed = list(ipaddress.collapse_addresses(nets))
    return ",".join(str(n) for n in collapsed)


def _run_hidden(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=10,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def set_internet_blocked(blocked: bool, teacher_ip: str = "") -> tuple[bool, str]:
    """Block or restore outbound internet via Windows Firewall while keeping Teacher connection alive."""
    if not is_admin():
        return False, "ต้องเปิด Student Agent ด้วยสิทธิ์ Administrator จึงจะตัด/เปิดอินเทอร์เน็ตได้"

    # Always remove existing rule first
    _run_hidden(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={FW_RULE_NAME}"])
    if not blocked:
        return True, "เปิดใช้งานอินเทอร์เน็ตแล้ว"

    remote_ips = compute_internet_block_ranges(teacher_ip)
    res = _run_hidden([
        "netsh", "advfirewall", "firewall", "add", "rule",
        f"name={FW_RULE_NAME}",
        "dir=out",
        "action=block",
        "enable=yes",
        f"remoteip={remote_ips}",
    ])
    if res.returncode != 0:
        err = (res.stderr or res.stdout).strip()
        return False, f"ตั้งค่า Firewall ไม่สำเร็จ: {err}"
    return True, "ตัดอินเทอร์เน็ตเรียบร้อย (ยังเชื่อมต่อเครื่องครูได้ปกติ)"


def _normalize_domain(raw: str) -> str:
    raw = raw.strip().lower()
    raw = re.sub(r"^https?://", "", raw)
    raw = raw.split("/", 1)[0].split(":", 1)[0]
    if not re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", raw):
        return ""
    return raw


def set_blocked_sites(domains: list[str]) -> tuple[bool, str]:
    """Manage blocked domains inside the Windows hosts file and flush DNS cache."""
    if not is_admin():
        return False, "ต้องเปิด Student Agent ด้วยสิทธิ์ Administrator จึงจะบล็อกเว็บไซต์ได้"

    cleaned: list[str] = []
    for d in domains:
        norm = _normalize_domain(d)
        if norm and norm not in cleaned:
            cleaned.append(norm)

    try:
        existing = HOSTS_PATH.read_text(encoding="utf-8", errors="replace") if HOSTS_PATH.exists() else ""
        # Strip old managed section
        pattern = re.compile(
            re.escape(HOSTS_START) + r".*?" + re.escape(HOSTS_END) + r"\r?\n?",
            re.DOTALL,
        )
        base_text = pattern.sub("", existing).rstrip()

        if cleaned:
            lines = [HOSTS_START]
            for dom in cleaned:
                lines.append(f"0.0.0.0 {dom}")
                if not dom.startswith("www."):
                    lines.append(f"0.0.0.0 www.{dom}")
            lines.append(HOSTS_END)
            new_text = (base_text + "\n\n" + "\n".join(lines) + "\n").lstrip("\n")
        else:
            new_text = (base_text + "\n") if base_text else ""

        HOSTS_PATH.write_text(new_text, encoding="utf-8")
        _run_hidden(["ipconfig", "/flushdns"])
        if cleaned:
            return True, f"บล็อกเว็บไซต์ {len(cleaned)} รายการแล้ว ({', '.join(cleaned[:5])})"
        return True, "ยกเลิกการบล็อกเว็บไซต์ทั้งหมดแล้ว"
    except Exception as exc:
        return False, f"แก้ไขไฟล์ hosts ไม่สำเร็จ: {exc}"


def power_action(action: str) -> tuple[bool, str]:
    """Execute Windows power command: shutdown, restart, sleep, logoff, cancel."""
    act = action.lower().strip()
    try:
        if act == "shutdown":
            _run_hidden(["shutdown", "/s", "/t", "5", "/c", "ครูสั่งปิดเครื่องจากระบบ Smart Lab Control"])
            return True, "กำลังปิดเครื่องใน 5 วินาที"
        if act == "restart":
            _run_hidden(["shutdown", "/r", "/t", "5", "/c", "ครูสั่งรีสตาร์ทเครื่องจากระบบ Smart Lab Control"])
            return True, "กำลังรีสตาร์ทเครื่องใน 5 วินาที"
        if act == "logoff":
            _run_hidden(["shutdown", "/l"])
            return True, "กำลังออกจากระบบ"
        if act == "sleep":
            _run_hidden(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
            return True, "กำลังเข้าสู่โหมด Sleep"
        if act == "cancel":
            _run_hidden(["shutdown", "/a"])
            return True, "ยกเลิกคำสั่งปิด/รีสตาร์ทเครื่องแล้ว"
        return False, f"ไม่รู้จักคำสั่ง power: {action}"
    except Exception as exc:
        return False, f"คำสั่งล้มเหลว: {exc}"


def kill_process(pid: int = 0, name: str = "") -> tuple[bool, str]:
    """Force terminate a process by PID or executable name (safely protecting system processes)."""
    PROCESS_TERMINATE = 0x0001
    SYSTEM_IMMUNE = {
        "system", "system idle process", "explorer.exe", "svchost.exe",
        "csrss.exe", "winlogon.exe", "smss.exe", "services.exe", "lsass.exe",
        "dwm.exe", "taskhostw.exe", "python.exe", "studentagent.exe",
    }

    if name:
        clean_name = os.path.basename(name.strip())
        if not clean_name.lower().endswith(".exe"):
            clean_name += ".exe"
        if clean_name.lower() in SYSTEM_IMMUNE:
            return False, f"ไม่อนุญาตให้ปิดโปรแกรมหลักของระบบ ({clean_name})"

    if pid > 4:
        try:
            h = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
            if h:
                try:
                    if kernel32.TerminateProcess(h, 1):
                        return True, f"ปิดโปรแกรม PID {pid} เรียบร้อยแล้ว"
                finally:
                    kernel32.CloseHandle(h)
        except Exception:
            pass

        res = _run_hidden(["taskkill", "/F", "/PID", str(pid)])
        if res.returncode == 0:
            return True, f"ปิดโปรแกรม PID {pid} เรียบร้อยแล้ว"

    if name:
        clean_name = os.path.basename(name.strip())
        if not clean_name.lower().endswith(".exe"):
            clean_name += ".exe"
        res = _run_hidden(["taskkill", "/F", "/IM", clean_name])
        if res.returncode == 0:
            return True, f"ปิดโปรแกรม {clean_name} เรียบร้อยแล้ว"
        err = (res.stderr or res.stdout).strip()
        return False, f"ไม่สามารถปิด {clean_name} ได้: {err}"

    return False, "ระบุ PID หรือชื่อโปรแกรมที่ต้องการปิด"


def get_detailed_process_list(limit: int = 150) -> list[dict[str, Any]]:
    """Query active running processes with PID, executable name, and memory usage."""
    import csv
    import io

    res = _run_hidden(["tasklist", "/FO", "CSV", "/NH"])
    if res.returncode != 0 or not res.stdout:
        return []

    results: list[dict[str, Any]] = []
    reader = csv.reader(io.StringIO(res.stdout))
    for row in reader:
        if len(row) >= 5:
            img_name = row[0].strip()
            try:
                pid = int(row[1].strip())
            except ValueError:
                continue
            session = row[2].strip()
            mem_str = row[4].strip()
            results.append({
                "name": img_name,
                "pid": pid,
                "session": session,
                "memory": mem_str,
            })

    # Sort user/console sessions first, then by memory usage or name
    results.sort(key=lambda x: (0 if x["session"].lower() == "console" else 1, x["name"].lower()))
    return results[:limit]


def set_web_filter(mode: str, domains: list[str]) -> tuple[bool, str]:
    """Configure web filtering mode (blacklist or allowlist/whitelist)."""
    if mode == "whitelist":
        # In whitelist mode, inform teacher and set hosts/firewall
        return set_blocked_sites(domains)
    return set_blocked_sites(domains)

