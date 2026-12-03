import argparse
import concurrent.futures
import ctypes
from datetime import datetime
import glob
import json
import os
import re
import subprocess
import sys
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
BB_DIR = os.path.join(BASE_DIR, "logs", "blackbox")
CREATE_NO_WINDOW = 0x08000000

DEFAULT_CONFIG = {
    "tick_seconds": 5.0,
    "max_session_files": 15,
    "max_file_mb": 15,
    "mutex_name": "Local\\WinNetBlackboxLogger",
    "tcp_probes": {
        "gw": ["192.168.0.1", 80],
        "dns": ["1.1.1.1", 443],
        "local_app": ["127.0.0.1", 8080],
    },
    "watched_processes": [
        {"tag": "PY", "exe": "python.exe"},
        {"tag": "PWSH", "exe": "powershell.exe"},
    ],
    "watched_ports": [8080],
    "tail_logs": [],
}

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)

kernel32.GetTickCount64.restype = ctypes.c_uint64
kernel32.CreateMutexW.restype = ctypes.c_void_p
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]


class PERFORMANCE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", ctypes.c_uint32),
        ("ProcessCount", ctypes.c_uint32),
        ("ThreadCount", ctypes.c_uint32),
    ]


def load_config(config_path: str) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(config_path):
        with open(config_path, "r", encoding="utf-8") as f:
            user_cfg = json.load(f)
        if isinstance(user_cfg, dict):
            cfg.update(user_cfg)
    else:
        print(
            f"[INFO] Config '{config_path}' not found, using built-in defaults. "
            "Copy config.example.json -> config.json to customize targets.",
            file=sys.stderr,
        )
    return cfg


def acquire_mutex(mutex_name: str):
    handle = kernel32.CreateMutexW(None, False, mutex_name)
    if not handle or ctypes.get_last_error() == 183:
        sys.exit(0)
    return handle


def mask_ip(text: str) -> str:
    return re.sub(r"\b(\d{1,3}\.\d{1,3})\.\d{1,3}\.\d{1,3}\b", r"\1.x.x", text)


def prune_old_sessions(max_session_files: int) -> None:
    os.makedirs(BB_DIR, exist_ok=True)
    files = sorted(glob.glob(os.path.join(BB_DIR, "session_*.log")))
    if len(files) >= max_session_files:
        for old_file in files[: len(files) - (max_session_files - 1)]:
            try:
                os.remove(old_file)
            except OSError:
                pass


def open_new_session_file(max_session_files: int):
    prune_old_sessions(max_session_files)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(BB_DIR, f"session_{stamp}.log")
    f = open(path, "a", encoding="utf-8", buffering=1)
    return path, f


def write_sync(f, lines: list[str]) -> None:
    if not lines:
        return
    for line in lines:
        f.write(line + "\n")
    f.flush()
    try:
        os.fsync(f.fileno())
    except OSError:
        pass


def get_sys_perf() -> tuple[int, float, float, int]:
    uptime_s = int(kernel32.GetTickCount64() // 1000)
    pi = PERFORMANCE_INFORMATION()
    pi.cb = ctypes.sizeof(PERFORMANCE_INFORMATION)
    if psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb):
        page = pi.PageSize or 4096
        ram_pct = round((1.0 - (pi.PhysicalAvailable / max(1, pi.PhysicalTotal))) * 100.0, 1)
        np_mb = round((pi.KernelNonpaged * page) / (1024.0 * 1024.0), 1)
        handles = int(pi.HandleCount)
        return uptime_s, ram_pct, np_mb, handles
    return uptime_s, -1.0, -1.0, -1


def tcp_probe(host: str, port: int, timeout: float = 0.8) -> str:
    import socket

    t0 = time.perf_counter()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, int(port)))
        ms = (time.perf_counter() - t0) * 1000.0
        return f"{ms:.0f}ms"
    except OSError as e:
        return f"ERR({getattr(e, 'winerror', None) or type(e).__name__})"
    finally:
        try:
            s.close()
        except OSError:
            pass


def run_probes(executor: concurrent.futures.ThreadPoolExecutor, tcp_probes: dict) -> dict[str, str]:
    futs = {
        name: executor.submit(tcp_probe, str(endpoint[0]), int(endpoint[1]))
        for name, endpoint in tcp_probes.items()
        if isinstance(endpoint, (list, tuple)) and len(endpoint) >= 2
    }
    return {name: fut.result() for name, fut in futs.items()}


def get_socket_stats(watched_ports: set[int]) -> dict:
    stats = {
        "est": 0,
        "syn_r": 0,
        "cw": 0,
        "tw": 0,
        "udp": 0,
        "watched_cli": 0,
        "sr_ips": set(),
    }
    try:
        res = subprocess.run(
            ["netstat", "-ano"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=3,
            creationflags=CREATE_NO_WINDOW,
        )
        for line in res.stdout.splitlines():
            parts = line.split()
            if not parts:
                continue
            proto = parts[0].upper()
            if proto == "UDP":
                stats["udp"] += 1
            elif proto == "TCP" and len(parts) >= 4:
                local_ep = parts[1]
                remote_ep = parts[2]
                state = parts[3].upper()
                if state == "ESTABLISHED":
                    stats["est"] += 1
                elif state == "SYN_RECEIVED":
                    stats["syn_r"] += 1
                    rip = remote_ep.rsplit(":", 1)[0].strip("[]")
                    if rip and not (rip.startswith("127.") or rip == "::1" or rip == "0.0.0.0"):
                        stats["sr_ips"].add(mask_ip(rip))
                elif state == "CLOSE_WAIT":
                    stats["cw"] += 1
                elif state == "TIME_WAIT":
                    stats["tw"] += 1

                lport = local_ep.rsplit(":", 1)[-1]
                if lport.isdigit():
                    port_num = int(lport)
                    is_loop = (
                        remote_ep.startswith("127.")
                        or remote_ep.startswith("[::1]")
                        or remote_ep.startswith("0.0.0.0")
                        or remote_ep.startswith("[::]")
                    )
                    if not is_loop and state in ("ESTABLISHED", "SYN_RECEIVED") and port_num in watched_ports:
                        stats["watched_cli"] += 1
    except Exception:
        pass
    return stats


def get_proc_flags(watched_processes: list[dict]) -> str:
    running = set()
    try:
        res = subprocess.run(
            ["tasklist", "/NH", "/FO", "CSV"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=3,
            creationflags=CREATE_NO_WINDOW,
        )
        for line in res.stdout.splitlines():
            if line.startswith('"'):
                name = line.split('"', 2)[1].lower()
                running.add(name)
    except Exception:
        return "?"

    parts = []
    for item in watched_processes:
        tag = str(item.get("tag", "?"))
        exe = str(item.get("exe", "")).lower()
        if exe:
            parts.append(f"{tag}{'+' if exe in running else '-'}")
    return "".join(parts) if parts else "-"


class IncrementalTailer:
    def __init__(self, tag: str, path: str, keywords: list[str]):
        self.tag = tag
        self.target_path = path
        self.keywords = [k.lower() for k in keywords]
        self.active_path = None
        self.offset = 0
        self.partial = ""

    def read_new_events(self) -> list[str]:
        if not self.target_path or not os.path.exists(self.target_path):
            return []
        try:
            size = os.path.getsize(self.target_path)
            if self.target_path != self.active_path:
                self.offset = size if self.active_path is None else 0
                self.active_path = self.target_path
                self.partial = ""
            elif size < self.offset:
                self.offset = 0
                self.partial = ""

            if size == self.offset:
                return []

            with open(self.target_path, "rb") as f:
                f.seek(self.offset)
                chunk = f.read(size - self.offset)
            self.offset += len(chunk)

            text = self.partial + chunk.replace(b"\x00", b"").decode("utf-8", errors="replace")
            if text.endswith("\n"):
                self.partial = ""
                lines = text.splitlines()
            else:
                parts = text.splitlines()
                self.partial = parts.pop() if parts else text
                lines = parts

            events = []
            for line in lines:
                low = line.lower()
                if not self.keywords or any(k in low for k in self.keywords):
                    events.append(mask_ip(line.strip())[:220])
                    if len(events) >= 4:
                        break
            return events
        except OSError:
            return []


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Windows network, socket, and process telemetry logger (blackbox)."
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help="Path to JSON configuration file (default: config.json beside script).",
    )
    parser.add_argument(
        "--ticks",
        type=int,
        default=0,
        help="Number of telemetry ticks to capture before exiting (0 = run continuously).",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config(args.config)

    tick_seconds = float(cfg.get("tick_seconds", 5.0))
    max_session_files = int(cfg.get("max_session_files", 15))
    max_file_bytes = int(cfg.get("max_file_mb", 15)) * 1024 * 1024
    mutex_name = str(cfg.get("mutex_name", "Local\\WinNetBlackboxLogger"))
    tcp_probes = cfg.get("tcp_probes", {})
    watched_processes = cfg.get("watched_processes", [])
    watched_ports = {int(p) for p in cfg.get("watched_ports", [])}

    tailers = []
    for item in cfg.get("tail_logs", []):
        if isinstance(item, dict) and item.get("path"):
            t = IncrementalTailer(
                tag=str(item.get("tag", "LOG")),
                path=str(item["path"]),
                keywords=list(item.get("keywords", ["error", "fatal"])),
            )
            t.read_new_events()
            tailers.append(t)

    _mutex_handle = acquire_mutex(mutex_name)
    session_path, log_f = open_new_session_file(max_session_files)

    try:
        legend = ",".join(f"{item.get('tag')}:{item.get('exe')}" for item in watched_processes if isinstance(item, dict))
        write_sync(
            log_f,
            [
                f"[{datetime.now():%Y-%m-%d %H:%M:%S}] [BLACKBOX-START] pid={os.getpid()} procs=({legend})"
            ],
        )

        ticks_done = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
            while True:
                t_start = time.monotonic()
                try:
                    if os.path.getsize(session_path) > max_file_bytes:
                        log_f.close()
                        session_path, log_f = open_new_session_file(max_session_files)
                        write_sync(log_f, [f"[{datetime.now():%Y-%m-%d %H:%M:%S}] [BLACKBOX-ROTATED]"])

                    uptime_s, ram_pct, np_mb, handles = get_sys_perf()
                    probes = run_probes(executor, tcp_probes)
                    socks = get_socket_stats(watched_ports)
                    procs = get_proc_flags(watched_processes)

                    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    probe_str = " ".join(f"{k}={v}" for k, v in probes.items()) or "none"
                    sr_ips_str = f",sr_ips={','.join(sorted(socks['sr_ips']))}" if socks["sr_ips"] else ""
                    main_line = (
                        f"[{ts}] up={uptime_s}s ram={ram_pct}% np={np_mb}MB h={handles} | "
                        f"{probe_str} | "
                        f"tcp(e={socks['est']},sr={socks['syn_r']},cw={socks['cw']},tw={socks['tw']}) "
                        f"udp={socks['udp']} watched_cli={socks['watched_cli']}{sr_ips_str} | "
                        f"procs={procs}"
                    )

                    out_lines = [main_line]
                    for tailer in tailers:
                        for ev in tailer.read_new_events():
                            out_lines.append(f"[{ts}]   [{tailer.tag}] {ev}")

                    write_sync(log_f, out_lines)
                except Exception as exc:
                    try:
                        write_sync(log_f, [f"[{datetime.now():%Y-%m-%d %H:%M:%S}] [BLACKBOX-ERR] {exc!r}"])
                    except OSError:
                        pass

                ticks_done += 1
                if args.ticks > 0 and ticks_done >= args.ticks:
                    break

                elapsed = time.monotonic() - t_start
                time.sleep(max(0.5, tick_seconds - elapsed))
    finally:
        try:
            log_f.close()
        except OSError:
            pass
        if _mutex_handle:
            kernel32.CloseHandle(_mutex_handle)


if __name__ == "__main__":
    main()
