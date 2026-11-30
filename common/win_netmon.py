"""Windows network & internet usage monitor using pure ctypes (iphlpapi + kernel32)."""

from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
import ipaddress
import re
import socket
import subprocess
import time
from typing import Any

iphlpapi = ctypes.windll.iphlpapi
kernel32 = ctypes.windll.kernel32
ws2_32 = ctypes.windll.ws2_32

AF_INET = 2
TCP_TABLE_OWNER_PID_ALL = 5
UDP_TABLE_OWNER_PID = 1
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

TCP_STATES = {
    1: "CLOSED",
    2: "LISTEN",
    3: "SYN_SENT",
    4: "SYN_RCVD",
    5: "ESTABLISHED",
    6: "FIN_WAIT1",
    7: "FIN_WAIT2",
    8: "CLOSE_WAIT",
    9: "CLOSING",
    10: "LAST_ACK",
    11: "TIME_WAIT",
    12: "DELETE_TCB",
}

IF_TYPE_ETHERNET = 6
IF_TYPE_SOFTWARE_LOOPBACK = 24
IF_TYPE_IEEE80211 = 71


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class MIB_IF_ROW2(ctypes.Structure):
    _fields_ = [
        ("InterfaceLuid", ctypes.c_uint64),
        ("InterfaceIndex", wintypes.ULONG),
        ("InterfaceGuid", GUID),
        ("Alias", ctypes.c_wchar * 257),
        ("Description", ctypes.c_wchar * 257),
        ("PhysicalAddressLength", wintypes.ULONG),
        ("PhysicalAddress", ctypes.c_ubyte * 32),
        ("PermanentPhysicalAddress", ctypes.c_ubyte * 32),
        ("Mtu", wintypes.ULONG),
        ("Type", wintypes.ULONG),
        ("TunnelType", ctypes.c_int),
        ("MediaType", ctypes.c_int),
        ("PhysicalMediumType", ctypes.c_int),
        ("AccessType", ctypes.c_int),
        ("DirectionType", ctypes.c_int),
        ("InterfaceAndOperStatusFlags", ctypes.c_ubyte),
        ("OperStatus", ctypes.c_int),
        ("AdminStatus", ctypes.c_int),
        ("MediaConnectState", ctypes.c_int),
        ("NetworkGuid", GUID),
        ("ConnectionType", ctypes.c_int),
        ("TransmitLinkSpeed", ctypes.c_uint64),
        ("ReceiveLinkSpeed", ctypes.c_uint64),
        ("InOctets", ctypes.c_uint64),
        ("InUcastPkts", ctypes.c_uint64),
        ("InNUcastPkts", ctypes.c_uint64),
        ("InDiscards", ctypes.c_uint64),
        ("InErrors", ctypes.c_uint64),
        ("InUnknownProtos", ctypes.c_uint64),
        ("InUcastOctets", ctypes.c_uint64),
        ("InMulticastOctets", ctypes.c_uint64),
        ("InBroadcastOctets", ctypes.c_uint64),
        ("OutOctets", ctypes.c_uint64),
        ("OutUcastPkts", ctypes.c_uint64),
        ("OutNUcastPkts", ctypes.c_uint64),
        ("OutDiscards", ctypes.c_uint64),
        ("OutErrors", ctypes.c_uint64),
        ("OutUcastOctets", ctypes.c_uint64),
        ("OutMulticastOctets", ctypes.c_uint64),
        ("OutBroadcastOctets", ctypes.c_uint64),
        ("OutQLen", ctypes.c_uint64),
    ]


class MIB_IF_TABLE2(ctypes.Structure):
    _fields_ = [
        ("NumEntries", wintypes.ULONG),
        ("Table", MIB_IF_ROW2 * 1),
    ]


class MIB_TCPROW_OWNER_PID(ctypes.Structure):
    _fields_ = [
        ("dwState", wintypes.DWORD),
        ("dwLocalAddr", wintypes.DWORD),
        ("dwLocalPort", wintypes.DWORD),
        ("dwRemoteAddr", wintypes.DWORD),
        ("dwRemotePort", wintypes.DWORD),
        ("dwOwningPid", wintypes.DWORD),
    ]


class MIB_UDPROW_OWNER_PID(ctypes.Structure):
    _fields_ = [
        ("dwLocalAddr", wintypes.DWORD),
        ("dwLocalPort", wintypes.DWORD),
        ("dwOwningPid", wintypes.DWORD),
    ]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(wintypes.ULONG)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


iphlpapi.GetIfTable2.argtypes = [ctypes.POINTER(ctypes.POINTER(MIB_IF_TABLE2))]
iphlpapi.GetIfTable2.restype = wintypes.DWORD
iphlpapi.FreeMibTable.argtypes = [ctypes.c_void_p]
iphlpapi.FreeMibTable.restype = None

iphlpapi.GetExtendedTcpTable.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG), wintypes.BOOL,
    wintypes.ULONG, ctypes.c_int, wintypes.ULONG,
]
iphlpapi.GetExtendedTcpTable.restype = wintypes.DWORD

iphlpapi.GetExtendedUdpTable.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG), wintypes.BOOL,
    wintypes.ULONG, ctypes.c_int, wintypes.ULONG,
]
iphlpapi.GetExtendedUdpTable.restype = wintypes.DWORD

kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32FirstW.restype = wintypes.BOOL
kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


def _dword_to_ipv4(val: int) -> str:
    return ".".join(str((val >> (8 * i)) & 0xFF) for i in range(4))


def _net_port(val: int) -> int:
    raw = val & 0xFFFF
    return ((raw & 0xFF) << 8) | ((raw >> 8) & 0xFF)


def get_process_map() -> dict[int, str]:
    """Return {pid: process_exe_name} using Toolhelp32 snapshot."""
    result: dict[int, str] = {0: "System Idle", 4: "System"}
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE or not snap:
        return result
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                result[int(entry.th32ProcessID)] = entry.szExeFile
                if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snap)
    return result


def get_network_interfaces() -> list[dict[str, Any]]:
    """Return active physical/virtual network interfaces with 64-bit byte counters."""
    table_ptr = ctypes.POINTER(MIB_IF_TABLE2)()
    err = iphlpapi.GetIfTable2(ctypes.byref(table_ptr))
    if err != 0 or not table_ptr:
        return []
    interfaces: list[dict[str, Any]] = []
    try:
        count = int(table_ptr.contents.NumEntries)
        base_addr = ctypes.addressof(table_ptr.contents.Table)
        row_size = ctypes.sizeof(MIB_IF_ROW2)
        for i in range(count):
            row = MIB_IF_ROW2.from_address(base_addr + i * row_size)
            # Filter to active hardware or real non-loopback interfaces with traffic or up status
            is_hw = bool(row.InterfaceAndOperStatusFlags & 0x01)
            if row.Type == IF_TYPE_SOFTWARE_LOOPBACK:
                continue
            if not is_hw and row.InOctets == 0 and row.OutOctets == 0:
                continue
            mac_len = min(int(row.PhysicalAddressLength), 8)
            mac = ":".join(f"{row.PhysicalAddress[j]:02X}" for j in range(mac_len)) if mac_len else ""
            if row.Type == IF_TYPE_IEEE80211 or row.PhysicalMediumType == 9:
                conn_kind = "Wi-Fi"
            elif row.Type == IF_TYPE_ETHERNET:
                conn_kind = "LAN"
            else:
                conn_kind = f"Other({row.Type})"
            interfaces.append({
                "index": int(row.InterfaceIndex),
                "alias": row.Alias,
                "description": row.Description,
                "kind": conn_kind,
                "mac": mac,
                "up": row.OperStatus == 1,
                "link_mbps": round(max(row.ReceiveLinkSpeed, row.TransmitLinkSpeed) / 1_000_000, 1),
                "in_bytes": int(row.InOctets),
                "out_bytes": int(row.OutOctets),
            })
    finally:
        iphlpapi.FreeMibTable(table_ptr)
    return interfaces


def get_wifi_info() -> dict[str, str]:
    """Query active Wi-Fi SSID & signal strength via netsh wlan show interfaces."""
    try:
        proc = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True, text=True, timeout=3, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0:
            return {}
        info: dict[str, str] = {}
        for line in proc.stdout.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                k = k.strip().lower()
                v = v.strip()
                if k == "ssid" and v:
                    info["ssid"] = v
                elif k == "signal" and v:
                    info["signal"] = v
                elif k == "state" and v:
                    info["state"] = v
                elif k == "radio type" and v:
                    info["radio"] = v
        return info
    except Exception:
        return {}


class BandwidthTracker:
    """Computes per-second download/upload speed and session totals across active adapters."""

    def __init__(self) -> None:
        self._last_time = 0.0
        self._last_in = 0
        self._last_out = 0
        self._start_in: int | None = None
        self._start_out: int | None = None

    def sample(self) -> dict[str, Any]:
        now = time.monotonic()
        ifaces = get_network_interfaces()
        up_ifaces = [x for x in ifaces if x["up"] and (x["in_bytes"] > 0 or x["out_bytes"] > 0 or x["kind"] in ("LAN", "Wi-Fi"))]
        if not up_ifaces:
            up_ifaces = ifaces

        total_in = sum(x["in_bytes"] for x in up_ifaces)
        total_out = sum(x["out_bytes"] for x in up_ifaces)

        if self._start_in is None:
            self._start_in = total_in
            self._start_out = total_out

        down_bps = 0.0
        up_bps = 0.0
        if self._last_time > 0 and now > self._last_time:
            dt = now - self._last_time
            if total_in >= self._last_in:
                down_bps = (total_in - self._last_in) / dt
            if total_out >= self._last_out:
                up_bps = (total_out - self._last_out) / dt

        self._last_time = now
        self._last_in = total_in
        self._last_out = total_out

        primary = next((x for x in up_ifaces if x["up"] and x["kind"] in ("LAN", "Wi-Fi")), None)
        if not primary and up_ifaces:
            primary = up_ifaces[0]

        return {
            "down_bps": round(down_bps, 1),
            "up_bps": round(up_bps, 1),
            "session_in_bytes": max(0, total_in - (self._start_in or 0)),
            "session_out_bytes": max(0, total_out - (self._start_out or 0)),
            "total_in_bytes": total_in,
            "total_out_bytes": total_out,
            "connection_kind": primary["kind"] if primary else "Unknown",
            "mac": primary["mac"] if primary else "",
            "adapter": primary["alias"] if primary else "",
            "interfaces": up_ifaces,
        }


_dns_cache: dict[str, tuple[float, str]] = {}


def resolve_ip_cached(ip: str, ttl: float = 300.0) -> str:
    """Fast cached reverse DNS lookup for public/LAN IPs."""
    if not ip or ip in ("0.0.0.0", "127.0.0.1", "::"):
        return ""
    now = time.monotonic()
    cached = _dns_cache.get(ip)
    if cached and (now - cached[0]) < ttl:
        return cached[1]
    name = ""
    try:
        old_timeout = socket.getdefaulttimeout()
        socket.setdefaulttimeout(0.25)
        try:
            name = socket.gethostbyaddr(ip)[0]
        finally:
            socket.setdefaulttimeout(old_timeout)
    except Exception:
        name = ""
    _dns_cache[ip] = (now, name)
    return name


def get_active_connections(resolve_dns: bool = False, limit: int = 200) -> dict[str, Any]:
    """Return active TCP & UDP connections mapped to owning processes."""
    proc_map = get_process_map()
    tcp_list: list[dict[str, Any]] = []
    udp_list: list[dict[str, Any]] = []

    # TCP
    tcp_err = 0
    size = wintypes.ULONG(0)
    r = iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), True, AF_INET, TCP_TABLE_OWNER_PID_ALL, 0)
    if size.value > 0:
        buf = (ctypes.c_ubyte * size.value)()
        r2 = iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), True, AF_INET, TCP_TABLE_OWNER_PID_ALL, 0)
        if r2 == 0:
            num = ctypes.c_uint32.from_buffer(buf, 0).value
            row_size = ctypes.sizeof(MIB_TCPROW_OWNER_PID)
            base = ctypes.addressof(buf) + 4
            for i in range(num):
                row = MIB_TCPROW_OWNER_PID.from_address(base + i * row_size)
                state = TCP_STATES.get(row.dwState, str(row.dwState))
                remote_ip = _dword_to_ipv4(row.dwRemoteAddr)
                remote_port = _net_port(row.dwRemotePort) if state != "LISTEN" else 0
                local_ip = _dword_to_ipv4(row.dwLocalAddr)
                local_port = _net_port(row.dwLocalPort)
                pid = int(row.dwOwningPid)
                if state == "LISTEN" and remote_ip == "0.0.0.0":
                    continue
                if remote_ip == "127.0.0.1" and local_ip == "127.0.0.1":
                    continue
                host = resolve_ip_cached(remote_ip) if (resolve_dns and remote_ip not in ("0.0.0.0", "127.0.0.1")) else ""
                tcp_list.append({
                    "proto": "TCP",
                    "pid": pid,
                    "process": proc_map.get(pid, f"PID:{pid}"),
                    "local": f"{local_ip}:{local_port}",
                    "remote_ip": remote_ip,
                    "remote_port": remote_port,
                    "remote_host": host,
                    "state": state,
                })
        else:
            tcp_err = r2
    elif r not in (0, 122):
        tcp_err = r

    # UDP
    size = wintypes.ULONG(0)
    iphlpapi.GetExtendedUdpTable(None, ctypes.byref(size), True, AF_INET, UDP_TABLE_OWNER_PID, 0)
    if size.value > 0:
        buf = (ctypes.c_ubyte * size.value)()
        if iphlpapi.GetExtendedUdpTable(buf, ctypes.byref(size), True, AF_INET, UDP_TABLE_OWNER_PID, 0) == 0:
            num = ctypes.c_uint32.from_buffer(buf, 0).value
            row_size = ctypes.sizeof(MIB_UDPROW_OWNER_PID)
            base = ctypes.addressof(buf) + 4
            for i in range(num):
                row = MIB_UDPROW_OWNER_PID.from_address(base + i * row_size)
                local_ip = _dword_to_ipv4(row.dwLocalAddr)
                local_port = _net_port(row.dwLocalPort)
                pid = int(row.dwOwningPid)
                if local_ip == "127.0.0.1":
                    continue
                udp_list.append({
                    "proto": "UDP",
                    "pid": pid,
                    "process": proc_map.get(pid, f"PID:{pid}"),
                    "local": f"{local_ip}:{local_port}",
                    "remote_ip": "*",
                    "remote_port": 0,
                    "remote_host": "",
                    "state": "OPEN",
                })

    # Prioritize ESTABLISHED external connections first
    tcp_list.sort(key=lambda x: (0 if x["state"] == "ESTABLISHED" else 1, x["process"], x["remote_ip"]))

    # Summarize top processes by active connections
    by_proc: dict[str, dict[str, Any]] = {}
    for item in tcp_list:
        pname = item["process"]
        entry = by_proc.setdefault(pname, {"process": pname, "established": 0, "total": 0, "remotes": set()})
        entry["total"] += 1
        if item["state"] == "ESTABLISHED":
            entry["established"] += 1
        if item["remote_ip"] not in ("0.0.0.0", "127.0.0.1"):
            entry["remotes"].add(item["remote_host"] or item["remote_ip"])

    proc_summary = [
        {
            "process": v["process"],
            "established": v["established"],
            "total": v["total"],
            "sample_remotes": sorted(v["remotes"])[:5],
        }
        for v in sorted(by_proc.values(), key=lambda e: (-e["established"], -e["total"], e["process"]))
    ]

    return {
        "tcp_count": len(tcp_list),
        "udp_count": len(udp_list),
        "established_count": sum(1 for x in tcp_list if x["state"] == "ESTABLISHED"),
        "connections": (tcp_list + udp_list)[:limit],
        "process_summary": proc_summary[:30],
        "error_code": tcp_err,
    }


def parse_arp_table() -> list[dict[str, str]]:
    """Read Windows ARP cache via `arp -a` to discover LAN/Wi-Fi devices."""
    devices: list[dict[str, str]] = []
    try:
        proc = subprocess.run(
            ["arp", "-a"],
            capture_output=True, text=True, timeout=5, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        current_iface = ""
        for line in proc.stdout.splitlines():
            m_iface = re.match(r"Interface:\s+([\d.]+)", line.strip())
            if m_iface:
                current_iface = m_iface.group(1)
                continue
            m_row = re.match(r"^\s*([\d.]+)\s+([0-9a-fA-F-]+)\s+(\w+)", line)
            if m_row:
                ip, mac, kind = m_row.group(1), m_row.group(2).upper().replace("-", ":"), m_row.group(3)
                # Skip multicast/broadcast
                try:
                    ip_obj = ipaddress.IPv4Address(ip)
                    if ip_obj.is_multicast or ip.endswith(".255") or ip == "255.255.255.255":
                        continue
                except ValueError:
                    continue
                devices.append({
                    "ip": ip,
                    "mac": mac,
                    "type": kind,
                    "interface_ip": current_iface,
                })
    except Exception:
        pass
    return devices


async def scan_lan_devices(local_ip: str, ping_sweep: bool = True) -> list[dict[str, Any]]:
    """Discover all devices on the local LAN/Wi-Fi subnet using ping sweep + ARP + DNS."""
    if ping_sweep and local_ip and not local_ip.startswith("127."):
        try:
            net = ipaddress.IPv4Network(f"{local_ip}/24", strict=False)
            sem = asyncio.Semaphore(48)

            async def _ping_one(ip_str: str) -> None:
                async with sem:
                    proc = await asyncio.create_subprocess_exec(
                        "ping", "-n", "1", "-w", "250", ip_str,
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    await proc.wait()

            await asyncio.gather(*(_ping_one(str(ip)) for ip in net.hosts()), return_exceptions=True)
        except Exception:
            pass

    arp_rows = parse_arp_table()
    # Filter to matching interface / private subnets and resolve hostnames concurrently
    loop = asyncio.get_running_loop()

    async def _enrich(row: dict[str, str]) -> dict[str, Any]:
        ip = row["ip"]
        hostname = await loop.run_in_executor(None, resolve_ip_cached, ip, 60.0)
        return {
            "ip": ip,
            "mac": row["mac"],
            "arp_type": row["type"],
            "interface_ip": row["interface_ip"],
            "hostname": hostname or "",
        }

    enriched = await asyncio.gather(*(_enrich(r) for r in arp_rows))
    # Deduplicate by IP
    seen: dict[str, dict[str, Any]] = {}
    for item in enriched:
        seen[item["ip"]] = item
    return sorted(seen.values(), key=lambda d: tuple(int(p) for p in d["ip"].split(".")))
