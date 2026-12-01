"""Secondary monitor detection and borderless/fullscreen Fake Hub launcher."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
from typing import Any, Dict, List, Optional


def list_monitors() -> List[Dict[str, Any]]:
    """Returns Windows display monitors with position, size, and primary flag."""
    monitors: List[Dict[str, Any]] = []
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        user32 = ctypes.windll.user32

        def _cb(h_mon, _hdc, _lprc, _data):
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(h_mon, ctypes.byref(info)):
                r = info.rcMonitor
                monitors.append({
                    "index": len(monitors),
                    "left": int(r.left),
                    "top": int(r.top),
                    "width": int(r.right - r.left),
                    "height": int(r.bottom - r.top),
                    "primary": bool(info.dwFlags & 1),
                })
            return 1

        proc_t = ctypes.WINFUNCTYPE(
            ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
        )
        user32.EnumDisplayMonitors(0, 0, proc_t(_cb), 0)
    except Exception:
        pass
    return monitors


def pick_secondary_monitor() -> Optional[Dict[str, Any]]:
    """Returns the first non-primary monitor, or the first monitor if only one exists."""
    mons = list_monitors()
    for m in mons:
        if not m.get("primary"):
            return m
    return mons[0] if mons else None


def _find_browser_exe() -> Optional[str]:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]
    for path in candidates:
        if path and Path(path).exists():
            return path
    return None


class Monitor2Controller:
    """Manages an isolated fullscreen/app browser window on Monitor 2."""

    def __init__(self, profile_dir: Path):
        self.profile_dir = profile_dir
        self.proc: Optional[subprocess.Popen] = None

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def open_display(self, url: str) -> Dict[str, Any]:
        self.close_display()
        exe = _find_browser_exe()
        if not exe:
            return {"success": False, "error": "Edge/Chrome not found"}

        mon = pick_secondary_monitor()
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        args = [
            exe,
            f"--app={url}",
            f"--user-data-dir={self.profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--start-fullscreen",
        ]
        if mon:
            args.extend([
                f"--window-position={mon['left']},{mon['top']}",
                f"--window-size={mon['width']},{mon['height']}",
            ])

        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"success": True, "monitor": mon, "pid": self.proc.pid}

    def close_display(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=2)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None
