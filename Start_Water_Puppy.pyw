"""Water Panda: a tiny roaming reminder companion for Windows."""

from __future__ import annotations

import csv
import ctypes
import json
import math
import time
import os
import random
import signal
import shutil
import sqlite3
import subprocess
import sys
import textwrap
import queue
import threading
import traceback
from contextlib import closing
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk
from scene_playback import scene_pose, scene_duration
from home_layout import HomePage, bind_page_wheel
from studio_visuals import COLORS, configure_studio, CompanionCard, breathing_pose
from locomotion import escape_target, run_step
from wardrobe import Wardrobe
from pose_appearance import fit_sequence
from organic_behavior import OrganicQueue, clock_in_window, activity_delay
from character_routines import STORIES, story_duration, story_pose, routine_pool
from desktop_effects import DesktopEffects
from playful_activities import compose_mirror, mirror_pose, MIRROR_DURATION, BOO_DURATION, PRANK_COOLDOWN_MINUTES, boo_phase
from collections import OrderedDict
from seasonal_themes import THEMES, PROP_KEYS, LUNAR_KEYS, resolve_theme, valid_birthday, normalize_custom_dates, festival_ranges


ACTIVITY_LABELS = {
    "feed":"Feed bamboo", "walk":"Walk", "run":"Run", "jump":"Jump", "cursor_follow":"Follow cursor",
    "cursor_avoid":"Avoid cursor", "log":"Play on log", "bamboo_hang":"Hang on bamboo",
    "kung_fu":"Kung fu", "wind_down":"Wind down",
    "sneeze":"Sneeze", "meditate":"Meditate", "sploot":"Sploot", "dance":"Dance",
    "forward_roll":"Somersault", "petting":"Petting", "bow":"Bow", "water":"Water reminder",
    "movement":"Movement break", "wave":"Wave", "groom":"Grooming",
    "peekaboo":"Peekaboo", "clap":"Clap", "blow_kiss":"Blow a kiss",
    "hiccup":"Hiccup", "victory":"Celebrate", "mirror":"Mirror surprise", "boo":"Boo prank",
}
ACTIVITY_LABELS.update({key: label for key, (label, _) in STORIES.items()})
THEME_EFFECT_LABELS = {"diwali": "Festival fireworks", "new_year": "New Year fireworks",
                       "holi": "Throw Holi colours", "birthday": "Birthday fireworks"}


def theme_activity_options(theme, manifest, effects_enabled=True):
    if theme not in PROP_KEYS or theme not in manifest:
        return ()
    options = [("scene", manifest[theme]["title"], True)]
    if theme in THEME_EFFECT_LABELS:
        options.append(("effect", THEME_EFFECT_LABELS[theme], bool(effects_enabled)))
    return tuple(options)


ACTIVITY_ALIASES = {
    "ear_rub":"groom", "wash_face":"groom", "belly_scratch":"groom",
    "yawn_stretch":"wind_down", "lazy_stretch":"wind_down", "sleep":"wind_down", "eat_bamboo":"feed", "wiggle":"dance", "greeting":"wave", "snore_sleep":"wind_down",
    "sit_on_log":"log", "balance_on_log":"log", "bored_shuffle":"log", "sit_down":"sploot",
    "wake_up":"wind_down", "carry_bamboo":"feed", "water_offer":"water", "alternate_offer":"water",
    "drink_water":"water", "alternate_hoop":"movement", "hula_hoop":"movement",
     "happy_idle":"wave", "sad":"bow",
}
ROUTINE_ACTIVITIES = ("groom", "wind_down", "meditate", "log", "dance", "kung_fu", "peekaboo", "bamboo_hang", "jump", "wave", "sploot", "petting", "bow", "clap", "blow_kiss", "sneeze", "hiccup", "victory", "mirror", "boo", "forward_roll")
ROUTINE_ACTIVITIES += tuple(STORIES)
GENTLE_ACTIVITIES = ROUTINE_ACTIVITIES[:2]
GROOM_SEQUENCE = (("wash_face", 3.0), ("ear_rub", 3.0), ("belly_scratch", 3.0))
WIND_DOWN_SEQUENCE = (("yawn_stretch", 3.0), ("lazy_stretch", 3.0), ("sleep", 18.0), ("wake_up", 4.0))

def sequence_pose(sequence, elapsed: float) -> tuple[str, float]:
    remaining = max(0.0, elapsed)
    for key, duration in sequence:
        if remaining < duration:
            return key, remaining
        remaining -= duration
    return sequence[-1][0], sequence[-1][1]

def wind_down_pose(elapsed: float) -> tuple[str, float]:
    return sequence_pose(WIND_DOWN_SEQUENCE, elapsed)

def fit_cloud_text(text: str, measure, width: int, max_lines: int) -> str:
    remaining = " ".join(str(text).split())
    lines = []
    for line_number in range(max_lines):
        chunk = ""
        for character in remaining:
            if chunk and measure(chunk + character) > width:
                break
            chunk += character
        if len(chunk) == len(remaining):
            lines.append(chunk)
            return "\n".join(lines)
        if line_number == max_lines-1:
            while chunk and measure(chunk + "…") > width:
                chunk = chunk[:-1]
            lines.append(chunk.rstrip() + "…")
            return "\n".join(lines)
        space = chunk.rfind(" ")
        if space > 0:
            chunk = chunk[:space]
        lines.append(chunk)
        remaining = remaining[len(chunk):].lstrip()
    return "\n".join(lines)

def parse_water_clock(value: str) -> str:
    value = str(value).strip().upper()
    for pattern in ("%H:%M", "%I:%M %p", "%I %p"):
        try:
            return datetime.strptime(value, pattern).strftime("%H:%M")
        except ValueError:
            pass
    raise ValueError("Use a time such as 09:00, 9 AM or 9:30 PM.")

def water_window_contains(now: datetime, start: str, end: str) -> bool:
    start = parse_water_clock(start)
    end = parse_water_clock(end)
    clock = now.strftime("%H:%M")
    if start == end:
        return True
    return start <= clock < end if start < end else clock >= start or clock < end

def next_water_window_time(now: datetime, start: str, end: str) -> datetime:
    if water_window_contains(now, start, end):
        return now
    hour, minute = map(int, parse_water_clock(start).split(":"))
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return candidate if candidate > now else candidate + timedelta(days=1)

def normalize_standing_sprite(sprite: Image.Image) -> Image.Image:
    return normalize_pose_sprite(sprite, 450 / 371)


def normalize_pose_sprite(sprite: Image.Image, scale: float) -> Image.Image:
    # Fixed scale for a whole row: retain genuine bending between frames.
    bbox = sprite.getchannel("A").getbbox()
    if not bbox:
        return sprite
    size = round(512 * scale)
    enlarged = sprite.resize((size, size), Image.Resampling.LANCZOS)
    enlarged.putalpha(enlarged.getchannel("A").point(lambda alpha: 255 if alpha >= 128 else 0))
    canvas = Image.new("RGBA", (512, 512))
    opaque_bottom = enlarged.getchannel("A").getbbox()[3]
    canvas.alpha_composite(enlarged, ((512-size)//2, 489-opaque_bottom))
    return canvas


class MenuRect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_long) for name in ("left", "top", "right", "bottom")]


class MenuGuiThreadInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("flags", ctypes.c_ulong)] + [
        (name, ctypes.c_void_p) for name in
        ("hwndActive", "hwndFocus", "hwndCapture", "hwndMenuOwner", "hwndMoveSize", "hwndCaret")
    ] + [("rcCaret", MenuRect)]


def windows_menu_active(thread_id: int | None = None) -> bool:
    if os.name != "nt":
        return False
    info = MenuGuiThreadInfo()
    info.cbSize = ctypes.sizeof(info)
    user32 = ctypes.windll.user32
    user32.GetGUIThreadInfo.argtypes = [ctypes.c_ulong, ctypes.POINTER(MenuGuiThreadInfo)]
    thread_id = thread_id or ctypes.windll.kernel32.GetCurrentThreadId()
    return bool(user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)) and info.flags & 0x14)



APP_NAME = "WaterPuppy"
APP_VERSION = 39
REMINDER_MINUTES = 30
WATER_DECLINE_SECONDS = 8
WALK_FRAME_ORDER = tuple(range(8))
WALK_STRIDE_PIXELS = 76
TRANSPARENT_COLOR = "#00ff01"
SMALL_WIDTH = 180
SMALL_HEIGHT = 184
PET_CENTER_Y = 94
PET_GROUND_Y = 169
PROMPT_WIDTH = 360
PROMPT_HEIGHT = 324
ACTIVE_TICK_MILLISECONDS = 40
IDLE_TICK_MILLISECONDS = 250
HIDDEN_TICK_MILLISECONDS = 1000

PALETTE = {
    "ink": "#332E48",
    "muted": "#746F86",
    "lavender": "#EEE8FF",
    "purple": "#8C72D8",
    "purple_dark": "#6651AF",
    "mint": "#DDF8EE",
    "teal": "#55BFA6",
    "cream": "#FFFCF6",
    "rose": "#FFE7EF",
    "sky": "#E3F4FF",
}

GLASS = COLORS

PET_LABELS = {"panda": "Panda"}

COMMON_STATES = ("meditate_hd",) + tuple(f"feed_{i}" for i in range(4)) + tuple(f"offer_{i}" for i in range(8)) + tuple(f"hoop_{i}" for i in range(8)) + tuple(f"clock_{i}" for i in range(6)) + (
    "water_bring",
    "bow_hd",
    "water_reach",
    "idle_hd",
    "normal",
    "blink",
    "asking",
    "happy",
    "sad",
    "yawn_1",
    "yawn_2",
    "sleep",
    "wave",
    "nuzzle",
    "kungfu",
    "stretch",
    "somersault",
    "sneeze",
    "meditate",
    "sploot",
    "staff",
    "bow",
    "fetch_look",
    "fetch_chase",
    "fetch_carry",
    "fetch_offer",
    "walk_right_1",
    "walk_right_2",
    "walk_right_3",
    "walk_right_4",
    "walk_right_5",
    "walk_right_6",
    "walk_right_7",
    "walk_right_8",
    "walk_left_1",
    "walk_left_2",
    "walk_left_3",
    "walk_left_4",
    "walk_left_5",
    "walk_left_6",
    "walk_left_7",
    "walk_left_8",
    "run_right_1",
    "run_right_2",
    "run_right_3",
    "run_right_4",
    "run_left_1",
    "run_left_2",
    "run_left_3",
    "run_left_4",
    "bored_1",
    "bored_2",
    "bored_3",
    "bored_4",
    "bored_5",
    "bored_6",
    "bored_7",
    "bored_8",
    "hula_1",
    "hula_2",
    "watch",
    "water",
    "bored_walk_right_1",
    "bored_walk_right_2",
    "bored_walk_left_1",
    "bored_walk_left_2",
)

PET_ACTIONS = {
    "panda": ("action_bamboo", "action_hang"),
}

FREE_IDLE_MOODS = (
    "stretch",
    "somersault",
    "sneeze",
    "meditate",
    "sploot",
    "bow",
)

EDGE_ACTIONS = ("bored_edge",)

PET_CHATTER = {
    "panda": (
        "Sip, stretch, repeat.",
        "Bamboo break!",
        "You’re doing lovely.",
        "A little water magic?",
    ),
}

PET_REACTIONS = {
    "panda": ("So cozy!", "Panda hug!", "Hehe!"),
}

TIME_CHATTER = {
    "morning": (
        "Good morning, sunshine!",
        "Tiny morning stretch?",
        "Panda mode: awake-ish.",
    ),
    "afternoon": (
        "Panda productivity patrol!",
        "How are you doing, really?",
        "A tiny pause can help.",
    ),
    "evening": (
        "You did enough today.",
        "Soft evening panda vibes.",
        "Shoulders down, deep breath.",
    ),
    "late": (
        "Still here with you.",
        "Late-night panda shift!",
        "Be gentle with yourself.",
    ),
}

WATER_PROMPTS = (
    "Water moment!",
    "Tiny sip check!",
    "Hydration high-five?",
    "Did you have some water?",
)

MOVEMENT_PROMPTS = (
    ("Hula with Mochi", "Stand, circle your hips, and move for one minute"),
    ("Tiny hoop break", "Roll your shoulders and move with your panda"),
    ("Uncurl with me", "Hula, stretch, or walk for one playful minute"),
)


def pythonw_path() -> Path:
    executable = Path(sys.executable)
    candidate = executable.with_name("pythonw.exe")
    return candidate if candidate.exists() else executable


def enable_windows_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


class StudioPageSwitcher:
    """Small navigation controller used instead of dated notebook tabs."""

    def __init__(self, pages: list[tk.Widget], buttons: list[tk.Button]) -> None:
        self.pages = pages
        self.buttons = buttons
        self.current = 0

    def winfo_exists(self) -> bool:
        return bool(self.pages and self.pages[0].winfo_exists())

    def select(self, index: int) -> None:
        if not 0 <= index < len(self.pages):
            return
        self.current = index
        self.pages[index].tkraise()
        for button_index, button in enumerate(self.buttons):
            selected = button_index == index
            button.configure(
                bg=GLASS["surface_hover"] if selected else GLASS["rail"],
                fg=GLASS["text"] if selected else GLASS["muted"],
                activebackground=GLASS["surface_hover"],
                activeforeground=GLASS["text"],
            )


class WindowsTray:
    """Dependency-free Windows notification-area icon and native menu."""

    WM_APP = 0x8000
    WM_TRAY = WM_APP + 41
    WM_COMMAND = 0x0111
    WM_DESTROY = 0x0002
    WM_CLOSE = 0x0010
    WM_LBUTTONDBLCLK = 0x0203
    WM_RBUTTONUP = 0x0205
    NIM_ADD = 0x00000000
    NIM_DELETE = 0x00000002
    NIF_MESSAGE = 0x00000001
    NIF_ICON = 0x00000002
    NIF_TIP = 0x00000004
    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x0010
    LR_DEFAULTSIZE = 0x0040
    MF_STRING = 0x0000
    MF_SEPARATOR = 0x0800
    TPM_RETURNCMD = 0x0100
    TPM_RIGHTBUTTON = 0x0002

    def __init__(self, icon_path: Path) -> None:
        self.icon_path = icon_path
        self.actions: queue.Queue[str] = queue.Queue()
        self.thread: threading.Thread | None = None
        self.hwnd = 0
        self.ready = threading.Event()
        self._wndproc = None
        self._nid = None
        self.roaming_enabled = True
        self.error = ""
        self.icon_added = False

    def start(self) -> None:
        if os.name != "nt" or self.thread is not None:
            return
        self.thread = threading.Thread(target=self._safe_message_loop, daemon=True)
        self.thread.start()
        self.ready.wait(timeout=2)

    def stop(self) -> None:
        if os.name != "nt" or not self.hwnd:
            return
        try:
            ctypes.windll.user32.PostMessageW(self.hwnd, self.WM_CLOSE, 0, 0)
        except (AttributeError, OSError):
            pass

    def get_action(self) -> str | None:
        try:
            return self.actions.get_nowait()
        except queue.Empty:
            return None

    def _safe_message_loop(self) -> None:
        try:
            self._message_loop()
        except Exception:
            self.error = traceback.format_exc()
            self.ready.set()

    def _message_loop(self) -> None:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        kernel32 = ctypes.windll.kernel32
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadIconW.restype = wintypes.HICON
        user32.DefWindowProcW.restype = ctypes.c_ssize_t

        WNDPROC = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t,
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
            ]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("hWnd", wintypes.HWND),
                ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT),
                ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128),
                ("dwState", wintypes.DWORD),
                ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256),
                ("uTimeoutOrVersion", wintypes.UINT),
                ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", ctypes.c_byte * 16),
                ("hBalloonIcon", wintypes.HICON),
            ]

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        user32.RegisterClassW.restype = wintypes.WORD
        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                         ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                         wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
        user32.DefWindowProcW.argtypes = [wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE,wintypes.LPCWSTR,wintypes.UINT,ctypes.c_int,ctypes.c_int,wintypes.UINT]
        user32.LoadIconW.argtypes = [wintypes.HINSTANCE,ctypes.c_void_p]
        user32.AppendMenuW.argtypes = [wintypes.HMENU,wintypes.UINT,ctypes.c_size_t,wintypes.LPCWSTR]
        user32.TrackPopupMenu.argtypes = [wintypes.HMENU,wintypes.UINT,ctypes.c_int,ctypes.c_int,ctypes.c_int,wintypes.HWND,ctypes.c_void_p]
        user32.TrackPopupMenu.restype = wintypes.UINT
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG),wintypes.HWND,wintypes.UINT,wintypes.UINT]
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.restype = ctypes.c_ssize_t
        user32.PostMessageW.argtypes = [wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD,ctypes.POINTER(NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL

        command_map = {
            1001: "open",
            1002: "ask_water",
            1003: "toggle_roam",
            1005: "reminder",
            1006: "pause",
            1007: "resume",
            1008: "exit",
        }

        def show_menu(hwnd: int) -> None:
            menu = user32.CreatePopupMenu()
            user32.AppendMenuW(menu, self.MF_STRING, 1001, "Open Panda Home")
            user32.AppendMenuW(menu, self.MF_SEPARATOR, 0, None)
            roaming_label = "Disable roaming" if self.roaming_enabled else "Enable roaming"
            user32.AppendMenuW(menu, self.MF_STRING, 1003, roaming_label)
            user32.AppendMenuW(menu, self.MF_STRING, 1002, "Ask for water now")
            user32.AppendMenuW(menu, self.MF_STRING, 1006, "Pause water reminders for 1 hour")
            user32.AppendMenuW(menu, self.MF_STRING, 1007, "Resume water reminders")
            user32.AppendMenuW(menu, self.MF_STRING, 1005, "Add personal reminder")
            user32.AppendMenuW(menu, self.MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, self.MF_STRING, 1008, "Exit Water Panda")
            point = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(point))
            user32.SetForegroundWindow(hwnd)
            selected = user32.TrackPopupMenu(
                menu,
                self.TPM_RETURNCMD | self.TPM_RIGHTBUTTON,
                point.x,
                point.y,
                0,
                hwnd,
                None,
            )
            user32.DestroyMenu(menu)
            action = command_map.get(int(selected))
            if action:
                self.actions.put(action)

        @WNDPROC
        def wndproc(hwnd, message, wparam, lparam):
            if message == self.WM_TRAY:
                event = int(lparam) & 0xFFFF
                if event == self.WM_LBUTTONDBLCLK:
                    self.actions.put("open")
                elif event == self.WM_RBUTTONUP:
                    show_menu(hwnd)
                return 0
            if message == self.WM_CLOSE:
                if self._nid is not None:
                    shell32.Shell_NotifyIconW(self.NIM_DELETE, ctypes.byref(self._nid))
                user32.DestroyWindow(hwnd)
                return 0
            if message == self.WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, message, wparam, lparam)

        self._wndproc = wndproc
        instance = kernel32.GetModuleHandleW(None)
        class_name = f"WaterPandaTray_{os.getpid()}"
        window_class = WNDCLASSW()
        window_class.lpfnWndProc = wndproc
        window_class.hInstance = instance
        window_class.lpszClassName = class_name
        user32.RegisterClassW(ctypes.byref(window_class))
        user32.CreateWindowExW.restype = wintypes.HWND
        hwnd = user32.CreateWindowExW(
            0, class_name, "Water Panda", 0, 0, 0, 0, 0,
            None, None, instance, None,
        )
        self.hwnd = int(hwnd or 0)
        if not self.hwnd:
            self.error = f"CreateWindowExW failed: {kernel32.GetLastError()}"
            self.ready.set()
            return

        icon = user32.LoadImageW(
            None,
            str(self.icon_path),
            self.IMAGE_ICON,
            0,
            0,
            self.LR_LOADFROMFILE | self.LR_DEFAULTSIZE,
        )
        if not icon:
            icon = user32.LoadIconW(None, 32512)
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP
        nid.uCallbackMessage = self.WM_TRAY
        nid.hIcon = icon
        nid.szTip = "Water Panda"
        self._nid = nid
        self.icon_added = bool(shell32.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(nid)))
        self.ready.set()

        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))


def set_startup(enabled: bool, script_path: Path) -> None:
    if os.name != "nt":
        return
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        key_path,
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        if enabled:
            command = (
                f'"{script_path}"'
                if script_path.suffix.lower() == ".exe"
                else f'"{pythonw_path()}" "{script_path}"'
            )
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass


def stop_installed_copy(install_dir: Path) -> None:
    pid_file = install_dir / "water_puppy.pid"
    if not pid_file.exists():
        return
    try:
        old_pid = int(pid_file.read_text(encoding="utf-8").strip())
        os.kill(old_pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass
    try:
        pid_file.unlink(missing_ok=True)
    except OSError:
        pass


def ensure_single_instance(app_dir: Path) -> None:
    pid_file = app_dir / "water_puppy.pid"
    if not pid_file.exists():
        return
    try:
        existing_pid = int(pid_file.read_text(encoding="utf-8").strip())
        if existing_pid != os.getpid():
            os.kill(existing_pid, 0)
            messagebox.showinfo(
                "Water Panda",
                "Your Water Panda is already playing on the desktop.",
            )
            raise SystemExit
    except (OSError, ValueError):
        try:
            pid_file.unlink(missing_ok=True)
        except OSError:
            pass


def install_and_restart_if_needed() -> None:
    if os.name != "nt":
        return
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve()
        set_startup(True, executable)
        for old_script in executable.parent.glob("Start_Water_*.pyw"):
            try:
                old_script.unlink()
            except OSError:
                pass
        return

    source_script = Path(__file__).resolve()
    install_dir = Path(os.environ["LOCALAPPDATA"]) / APP_NAME

    if source_script.parent == install_dir:
        set_startup(True, source_script)
        for pattern in ("Start_Water_Puppy.pyw", "Start_Water_Panda_v*.pyw"):
            for old_script in install_dir.glob(pattern):
                if old_script == source_script:
                    continue
                try:
                    old_script.unlink()
                except OSError:
                    pass
        return

    install_dir.mkdir(parents=True, exist_ok=True)
    version_stamp = datetime.now().strftime("%Y%m%d%H%M%S%f")
    installed_script = install_dir / (
        f"Start_Water_Panda_v{APP_VERSION}_{version_stamp}.pyw"
    )

    # Always install to a new filename. Windows may keep the previous Python
    # script locked briefly while its background process is closing.
    shutil.copy2(source_script, installed_script)
    installed_assets = install_dir / "assets"
    source_assets = source_script.parent / "assets"
    if installed_assets.exists():
        for obsolete_pattern in ("puppy_*.png", "penguin_*.png"):
            for obsolete_asset in installed_assets.glob(obsolete_pattern):
                try:
                    obsolete_asset.unlink()
                except OSError:
                    pass
        current_asset_names = {
            asset.name for asset in source_assets.iterdir() if asset.is_file()
        }
        for installed_asset in installed_assets.glob("panda_*.png"):
            if installed_asset.name not in current_asset_names:
                try:
                    installed_asset.unlink()
                except OSError:
                    pass
    shutil.copytree(
        source_assets,
        install_dir / "assets",
        dirs_exist_ok=True,
    )
    stop_installed_copy(install_dir)
    set_startup(True, installed_script)
    subprocess.Popen(
        [str(pythonw_path()), str(installed_script)],
        cwd=str(install_dir),
        close_fds=True,
    )
    messagebox.showinfo(
        "Water Panda",
        "Your Water Panda is ready.\n\n"
        "Click it for a little reaction, drag it anywhere, or "
        "double-click to open Panda Home.",
    )
    raise SystemExit


class WaterPet:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("Water Panda")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=TRANSPARENT_COLOR)
        try:
            self.root.wm_attributes("-transparentcolor", TRANSPARENT_COLOR)
        except tk.TclError:
            pass

        self.canvas = tk.Canvas(
            self.root,
            width=SMALL_WIDTH,
            height=SMALL_HEIGHT,
            bg=TRANSPARENT_COLOR,
            highlightthickness=0,
        )
        self.canvas.pack()

        self.app_dir = (
            Path(sys.executable).resolve().parent
            if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parent
        )
        data_dir = Path(os.environ.get("WATER_PANDA_DATA_DIR", str(self.app_dir)))
        data_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = data_dir / "settings.json"
        self.database_path = data_dir / "water_history.db"
        self.images = self._load_images()
        self._initialize_database()
        self.cache_date = datetime.now().date()
        self.today_total_cache = self._today_total()

        self.settings = self._load_settings()
        self.pat_count = int(self.settings["pat_count"])
        self.adopted_at = str(self.settings["adopted_at"])
        self.pet_type = tk.StringVar(value=self.settings["pet"])
        self.pet_name = tk.StringVar(value=self.settings["name"])
        self.roam_enabled = tk.BooleanVar(value=self.settings["wander"])
        self.sound_enabled = tk.BooleanVar(value=self.settings["sound"])
        self.hide_fullscreen = tk.BooleanVar(
            value=self.settings["hide_fullscreen"]
        )
        self.theme_mode = tk.StringVar(value=self.settings["theme_mode"])
        self.birthday = tk.StringVar(value=self.settings["birthday"])
        self.theme_hemisphere = tk.StringVar(value=self.settings["theme_hemisphere"])
        self.thanksgiving_region = tk.StringVar(value=self.settings["thanksgiving_region"])
        self.theme_activity_minutes = tk.IntVar(value=self.settings["theme_activity_minutes"])
        self.theme_activity_enabled = tk.BooleanVar(value=self.settings["theme_activity_enabled"])
        self.theme_effects_enabled = tk.BooleanVar(value=self.settings["theme_effects_enabled"])
        self.desktop_effects = DesktopEffects(self.root)
        self.theme_enabled = {key: tk.BooleanVar(value=key in self.settings["theme_enabled"]) for key in PROP_KEYS}
        self.theme_feedback = tk.StringVar(value="")
        self.next_theme_activity = datetime.now() + timedelta(minutes=self.theme_activity_minutes.get())
        self.personality = tk.StringVar(value=self.settings["personality"])
        self.cursor_mode = tk.StringVar(value=self.settings["cursor_mode"])
        self.cursor_session_kind = ""
        self.cursor_session_until = None
        self.last_routine_key = ""
        self.cursor_games = tk.BooleanVar(value=self.settings["cursor_games"])
        self.sleep_enabled = tk.BooleanVar(value=self.settings["sleep_enabled"])
        self.roam_rest_seconds = tk.IntVar(value=self.settings["roam_rest_seconds"])
        self.sleep_after_minutes = tk.IntVar(value=self.settings["sleep_after_minutes"])
        self.yawn_after_seconds = tk.IntVar(value=self.settings["yawn_after_seconds"])
        self.auto_activity = tk.StringVar(value=self.settings["auto_activity"])
        self.hunger_enabled = tk.BooleanVar(value=self.settings["hunger_enabled"])
        self.hunger_minutes = tk.IntVar(value=self.settings["hunger_minutes"])
        self.hungry = False
        self.hunger_requested = False
        self.next_hunger = datetime.now() + timedelta(minutes=self.hunger_minutes.get())
        self.walk_frame_ms = tk.IntVar(value=self.settings["walk_frame_ms"])
        self.routine_enabled = {key: tk.BooleanVar(value=key in self.settings["routine_activities"]) for key in ROUTINE_ACTIVITIES}
        self.pranks_enabled = tk.BooleanVar(value=self.settings["pranks_enabled"])
        self.next_prank = datetime.now() + timedelta(minutes=PRANK_COOLDOWN_MINUTES)
        self.playful_photos = OrderedDict()
        self.manual_motion_until = None
        self.routine_index = 0
        self.organic_queue = OrganicQueue()
        self.night_enabled = tk.BooleanVar(value=self.settings["night_enabled"])
        self.night_start = tk.StringVar(value=self.settings["night_start"])
        self.night_end = tk.StringVar(value=self.settings["night_end"])
        self.night_check_minutes = tk.IntVar(value=self.settings["night_check_minutes"])
        self.night_corner = tk.StringVar(value=self.settings["night_corner"])
        self.night_active = False
        self.night_phase = ""
        self.night_next_check = None
        self.night_manual_until = None
        self.night_feedback = tk.StringVar(value="")
        self.activity_minutes = tk.IntVar(value=self.settings["activity_minutes"])
        self.next_idle_activity = datetime.now() + timedelta(seconds=activity_delay(self.activity_minutes.get(), self.personality.get()))
        self.movement_enabled = tk.BooleanVar(
            value=self.settings["movement_enabled"]
        )
        self.movement_minutes = tk.IntVar(
            value=self.settings["movement_minutes"]
        )
        self.water_window_enabled = tk.BooleanVar(value=self.settings["water_window_enabled"])
        self.water_start = tk.StringVar(value=self.settings["water_start"])
        self.water_end = tk.StringVar(value=self.settings["water_end"])
        self.water_schedule_feedback = tk.StringVar(value="")
        self.water_prompt_manual = False
        self.state = "normal"
        self.water_prompt_text = random.choice(WATER_PROMPTS)
        self.frame = 0
        self.animation_epoch = time.monotonic()
        self.prompt_visible = False
        self.water_prompt_deferred = False
        self.happy_until: datetime | None = None
        self.sad_until: datetime | None = None
        self.next_reminder = datetime.now() + timedelta(
            minutes=REMINDER_MINUTES
        )
        self.last_logged_amount = 0
        self.drag_offset_x = 0
        self.drag_offset_y = 0
        self.width = SMALL_WIDTH
        self.height = SMALL_HEIGHT
        self.pet_x = 0.0
        self.pet_y = 0.0
        self.target_x = 0.0
        self.target_y = 0.0
        self.walk_speed = 3.0
        self.walk_direction = "left"
        self.motion_mode = "idle"
        self.current_action: str | None = None
        self.pending_edge_action: str | None = None
        self.action_until: datetime | None = None
        self.action_started_at = datetime.now()
        self.dragging = False
        self.drag_moved = False
        self.drag_start_root = (0, 0)
        self.drag_samples: list[tuple[datetime, int, int]] = []
        self.velocity_x = 0.0
        self.velocity_y = 0.0
        self.idle_until = datetime.now() + timedelta(seconds=2)
        self.chatter_until: datetime | None = None
        self.chatter_text = ""
        self.chatter_window: tk.Toplevel | None = None
        self.chatter_label: tk.Label | None = None
        self.chatter_canvas: tk.Canvas | None = None
        self.chatter_geometry = ""
        self.next_chatter = datetime.now() + timedelta(
            seconds=random.uniform(45, 95)
        )
        self.idle_mood = ""
        self.idle_mood_until: datetime | None = None
        self.idle_mood_started_at = datetime.now()
        self.action_sequence_stage = -1
        self.next_idle_mood = datetime.now() + timedelta(
            seconds=random.uniform(25, 55)
        )
        self.next_cursor_reaction = datetime.now() + timedelta(seconds=2)
        self.cursor_escape_until: datetime | None = None
        self.fetch_origin: tuple[float, float] | None = None
        self.fetch_pause_until: datetime | None = None
        self.inactivity_yawn_shown = False
        self.user_was_inactive = False
        self.system_idle_seconds_cache = 0.0
        self.last_system_idle_check = datetime.min
        self.hovering = False
        self.particles: list[dict[str, float | str]] = []
        self.reminders_paused_until: datetime | None = None
        self.next_movement_reminder = datetime.now() + timedelta(
            minutes=self.movement_minutes.get()
        )
        self.last_schedule_check = datetime.min
        self.last_fullscreen_check = datetime.min
        self.alert_window: tk.Toplevel | None = None
        self.alert_pet_label: tk.Label | None = None
        self.alert_icon_label: tk.Label | None = None
        self.active_alert_id: int | None = None
        self.active_alert_kind = ""
        self.alert_title = ""
        self.alert_subtitle = ""
        self.attention_started_at: datetime | None = None
        self.attention_stage = 0
        self.next_attention_nudge: datetime | None = None
        self.attention_sound_played = False
        self.reminder_tree: ttk.Treeview | None = None
        self.history_feedback_var = tk.StringVar()
        self.undo_confirmation_id = None
        self.reminder_feedback_var = tk.StringVar()
        self.reminder_title_var = tk.StringVar()
        self.reminder_date_var = tk.StringVar()
        self.reminder_time_var = tk.StringVar(value="01:00 PM")
        self.date_display_to_iso: dict[str, str] = {}
        self.window_ledge_cache: list[tuple[int, int, int]] = []
        self.window_ledge_cache_at = datetime.min
        self.was_hidden_for_fullscreen = False
        self.history_window: tk.Toplevel | None = None
        self.daily_tree: ttk.Treeview | None = None
        self.entry_tree: ttk.Treeview | None = None
        self.today_label: ttk.Label | None = None
        self.summary_label: ttk.Label | None = None
        self.chart_canvas: tk.Canvas | None = None
        self.name_entry: ttk.Entry | None = None
        self.studio_notebook: ttk.Notebook | None = None
        self.memories_label: ttk.Label | None = None
        self.tray = WindowsTray(self.app_dir / "assets" / "panda.ico")
        self.tray.roaming_enabled = self.roam_enabled.get()

        self._place_bottom_right()
        self.root.after(60, self._apply_pet_window_style)
        self._build_menu()
        self._bind_events()
        self._write_pid()
        self.tray.start()
        self.root.after(500, self._poll_tray)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._tick()

    def _poll_tray(self) -> None:
        while True:
            action = self.tray.get_action()
            if action is None:
                break
            if action == "open":
                self.show_history()
            elif action == "ask_water":
                self.show_prompt()
            elif action == "toggle_roam":
                self.roam_enabled.set(not self.roam_enabled.get())
                self._toggle_roaming()
            elif action == "reminder":
                self.show_reminders()
            elif action == "pause":
                self.pause_reminders()
            elif action == "resume":
                self.resume_reminders()
            elif action == "exit":
                self.close()
                return
        try:
            self.root.after(500, self._poll_tray)
        except tk.TclError:
            pass

    def _quick_log_water(self, millilitres: int) -> None:
        self.prompt_visible = True
        self.record_water(millilitres)
        self._show_chatter(f"{millilitres} ml logged from the tray ✦", seconds=4)

    def _load_images(self) -> dict[str, dict[str, ImageTk.PhotoImage]]:
        assets = self.app_dir / "assets"
        self.image_pil = {}
        self.wardrobe = Wardrobe(assets)
        self.styled_photos = OrderedDict()
        loaded: dict[str, dict[str, ImageTk.PhotoImage]] = {}
        for pet in PET_LABELS:
            loaded[pet] = {}
            states = COMMON_STATES + PET_ACTIONS[pet]
            for state in states:
                with Image.open(assets / f"{pet}_{state}.png") as opened:
                    sprite = opened.convert("RGBA")
                sprite.thumbnail((172, 172), Image.Resampling.LANCZOS)
                canvas = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
                canvas.alpha_composite(
                    sprite,
                    ((180 - sprite.width) // 2, (180 - sprite.height) // 2),
                )
                # Windows color-key windows cannot display partial alpha:
                # Tk blends translucent fur with the green key, leaving a halo.
                # Keep opaque fur pixels and make the fringe fully transparent.
                canvas.putalpha(canvas.getchannel("A").point(
                    lambda alpha: 255 if alpha >= 128 else 0
                ))
                loaded[pet][state] = ImageTk.PhotoImage(canvas)
                if pet == "panda":self.image_pil[state] = canvas.copy()
        with Image.open(assets / "panda_somersault.png") as opened:
            rolling = opened.convert("RGBA")
        rolling.thumbnail((132, 132), Image.Resampling.LANCZOS)
        for frame in range(16):
            sprite = rolling.rotate(-22.5 * frame, Image.Resampling.BICUBIC, expand=True)
            sprite.thumbnail((166, 166), Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (180, 180))
            canvas.alpha_composite(sprite, ((180-sprite.width)//2, (180-sprite.height)//2))
            canvas.putalpha(canvas.getchannel("A").point(lambda a: 255 if a >= 128 else 0))
            loaded["panda"][f"roll_{frame}"] = ImageTk.PhotoImage(canvas)
            self.image_pil[f"roll_{frame}"] = canvas.copy()
        self.pack_manifest = json.loads((assets / "sprite_collection_manifest.json").read_text(encoding="utf-8"))
        for key, metadata in self.pack_manifest.items():
            # The integrated artwork already shares a head scale and floor.
            # Enlarging only four upright rows made the panda change size
            # whenever it sat down, walked, or went to sleep.
            variants = (key, key + "_left") if key in ("walk", "run", "bored_shuffle") else (key,)
            for variant in variants:
                sources=[]
                names=[]
                for i in range(metadata["frames"]):
                    with Image.open(assets / f"pack_{variant}_{i}.png") as opened:
                        sources.append(opened.convert("RGBA"))
                    names.append(f"pack_{variant}_{i}")
                for name,(sprite,geometry) in zip(names,fit_sequence(sources,names)):
                    loaded["panda"][name] = ImageTk.PhotoImage(sprite)
                    self.image_pil[name] = sprite.copy()
                    self.wardrobe.geometry[name] = geometry
                    prop_path=assets/(name.replace('pack_','prop_',1)+'.png')
                    if prop_path.exists():
                        with Image.open(prop_path) as opened:
                            source_mask=opened.convert('L')
                        source=sources[names.index(name)]
                        old_bounds=source.getchannel('A').point(lambda a:255 if a>=128 else 0).getbbox()
                        new_bounds=sprite.getchannel('A').getbbox()
                        mask=Image.new('L',sprite.size)
                        if old_bounds and new_bounds:
                            region=source_mask.crop(old_bounds).resize((new_bounds[2]-new_bounds[0],new_bounds[3]-new_bounds[1]),Image.Resampling.LANCZOS)
                            mask.paste(region,new_bounds[:2])
                        self.wardrobe.prop_masks[name]=mask
        for index in range(8):
            with Image.open(assets / f"pack_mirror_{index}.png") as opened:
                sprite=opened.convert("RGBA")
            self.image_pil[f"pack_mirror_{index}"]=sprite
            loaded["panda"][f"pack_mirror_{index}"]=ImageTk.PhotoImage(sprite)
        with Image.open(assets / "mirror_prop.png") as opened:
            self.mirror_prop=opened.convert("RGBA")
        self.scene_manifest = json.loads((assets / "scene_manifest.json").read_text(encoding="utf-8"))
        self.scene_images = {}
        for key, metadata in self.scene_manifest.items():
            self.scene_images[key] = []
            for index in range(metadata["frames"]):
                with Image.open(assets / f"scene_{key}_{index}.png") as opened:
                    sprite = opened.convert("RGBA").resize((360 if key == "peekaboo" else 180,180), Image.Resampling.LANCZOS)
                sprite.putalpha(sprite.getchannel("A").point(lambda a:255 if a>=128 else 0))
                self.scene_images[key].append(ImageTk.PhotoImage(sprite))
                self.image_pil[f"scene_{key}_{index}"] = sprite.copy()
        return loaded

    def _styled_image(self, name):
        if not hasattr(self,"wardrobe") or self._current_theme() == "classic":
            if name.startswith("scene_"):
                key,index = name[6:].rsplit("_",1)
                return self.scene_images[key][int(index)]
            return self.images["panda"][name]
        theme = self._current_theme()
        cache_key = (theme,name)
        if cache_key not in self.styled_photos:
            sprite=self.wardrobe.dress(self.image_pil[name],theme,name)
            self.styled_photos[cache_key]=ImageTk.PhotoImage(sprite)
            while len(self.styled_photos)>96:self.styled_photos.popitem(last=False)
        self.styled_photos.move_to_end(cache_key)
        return self.styled_photos[cache_key]

    def _pack_image(self, key: str, elapsed: float = 0.0, index: int | None = None):
        metadata = self.pack_manifest[key]
        if index is None and metadata.get("playback_order"):
            order=metadata["playback_order"]
            slot=max(0,int(elapsed/metadata["seconds_per_frame"]))
            slot=slot%len(order) if metadata["mode"]=="loop" else min(len(order)-1,slot)
            index=order[slot]
        if index is None and metadata.get("frame_seconds"):
            timings = metadata["frame_seconds"]
            position = max(0,elapsed) % sum(timings) if metadata["mode"] == "loop" else max(0,elapsed)
            index = len(timings)-1
            accumulated = 0.0
            for frame,duration in enumerate(timings):
                accumulated += duration
                if position < accumulated:
                    index = frame
                    break
        if index is None:
            index = max(0, int(elapsed / metadata["seconds_per_frame"]))
            index = index % metadata["frames"] if metadata["mode"] == "loop" else min(metadata["frames"]-1,index)
        return self._styled_image(f"pack_{key}_{index}")

    def _image(self, state: str) -> ImageTk.PhotoImage:
        now = datetime.now()
        started = getattr(self, "idle_mood_started_at", now) if getattr(self,"idle_mood","") else getattr(self,"action_started_at",now)
        elapsed = max(0.0,(now-started).total_seconds())
        if state.startswith("packframe:"):
            _, key, index = state.split(":")
            return self._pack_image(key, index=int(index))
        if state.startswith(("walk_", "run_")):
            parts = state.split("_");key=parts[0]
            if key == "walk":
                # Use complete coordinated key poses, never assembled limb pieces.
                index=WALK_FRAME_ORDER[(int(parts[2])-1)%len(WALK_FRAME_ORDER)]
                variant="walk_left" if parts[1]=="left" else "walk"
                return self._styled_image(f"pack_{variant}_{index}")
            index = (int(parts[2]) - 1) % self.pack_manifest[key]["frames"]
            variant = key + "_left" if parts[1] == "left" else key
            return self._styled_image(f"pack_{variant}_{index}")
        for prefix,key in (("offer_","water_offer"),("hoop_","hula_hoop"),("clock_","watch")):
            if state.startswith(prefix):
                return self._pack_image(key,index=int(state.rsplit("_",1)[1]))
        aliases = {"normal":"happy_idle","blink":"happy_idle","happy":"victory","sad":"sad",
                   "asking":"cursor_follow","wave":"wave","nuzzle":"petting","kungfu":"kung_fu",
                   "bow":"bow","stretch":"lazy_stretch","sneeze":"sneeze","sploot":"sploot",
                   "yawn_1":"yawn_stretch","yawn_2":"yawn_stretch","sleep":"sleep","staff":"carry_bamboo",
                   "fetch_look":"fetch","fetch_chase":"chase_ball","fetch_carry":"fetch","fetch_offer":"catch_ball",
                   "somersault":"forward_roll"}
        if state in aliases:
            if state in ("normal","blink","sad"):elapsed=now.timestamp()
            if state in ("normal", "blink"):
                base = self._pack_image(aliases[state], elapsed)
                # Determine the same pose as the ordinary animation, then breathe it.
                name = next((name for name, photo in self.images["panda"].items()
                             if photo is base), None) if self._current_theme() == "classic" else None
                if name is None:
                    # Seasonal frames already use a bounded cache keyed by theme/name.
                    name = next((key[1] for key, photo in self.styled_photos.items() if photo is base), None)
                if name:
                    phase = int(time.monotonic() % 4.8 / 4.8 * 24)
                    key = (self._current_theme(), name, phase)
                    cache = getattr(self, "breathing_photos", None)
                    if cache is None:
                        cache = self.breathing_photos = OrderedDict()
                    if key not in cache:
                        raw = self.image_pil[name]
                        dressed = raw if key[0] == "classic" else self.wardrobe.dress(raw, key[0], name)
                        cache[key] = ImageTk.PhotoImage(breathing_pose(dressed, phase/24))
                        while len(cache) > 144:
                            cache.popitem(last=False)
                    cache.move_to_end(key)
                    return cache[key]
                return base
            return self._pack_image(aliases[state],elapsed)
        if state == "meditate":state="meditate_hd"
        return self._styled_image(state)

    def _play_pack_animation(self, key: str) -> None:
        if self.prompt_visible or self.active_alert_kind or self.dragging or self.state == "sad":
            return
        canonical=ACTIVITY_ALIASES.get(key,key)
        if canonical != key or key in ("cursor_follow","cursor_avoid"):
            self._play_activity(canonical)
            return
        metadata = self.pack_manifest[key]
        if key in ("walk", "run"):
            self.manual_motion_until = datetime.now() + timedelta(minutes=5)
            self._test_walk_across_screen()
            if key == "run":
                self.walk_speed = 7.5
                self.motion_mode = "escaping"
                self.cursor_escape_until = datetime.now() + timedelta(seconds=8)
            return
        if metadata["edge_only"]:
            self._start_edge_activity("pack:" + key)
            left,top,right,bottom=self._screen_bounds()
            self.target_x=float(left if self.pet_x < (left+right)/2 else right-SMALL_WIDTH)
            self.target_y=max(top,min(self.pet_y,bottom-SMALL_HEIGHT))
            self.walk_direction="left" if self.target_x<self.pet_x else "right"
            return
        seconds = max(4.0,metadata["frames"]*metadata["seconds_per_frame"]+1.0)
        self._play_test_animation("pack:" + key, seconds)

    def _play_activity(self, key: str, automatic: bool = False) -> None:
        if self.prompt_visible or self.active_alert_kind or self.dragging or self.state == "sad":
            return
        if not automatic and hasattr(self, "night_manual_until"):
            self.night_manual_until = datetime.now() + timedelta(minutes=1)
            if self.idle_mood in ("night_sleep", "night_check", "night_settle"):
                self.idle_mood = ""
                self.idle_mood_until = None
            self.night_phase = ""
        if key in ("mirror", "boo"):
            now=datetime.now()
            if automatic and (not self.pranks_enabled.get() or now < self.next_prank):
                return
            self.next_prank=now+timedelta(minutes=PRANK_COOLDOWN_MINUTES)
            self._close_chatter_card()
            self._play_test_animation("mirror_surprise" if key=="mirror" else "boo_prank", MIRROR_DURATION if key=="mirror" else BOO_DURATION)
            self.prank_caption_stage=-1
            self._resize_anchored(360 if key=="mirror" else SMALL_WIDTH,SMALL_HEIGHT)
            return
        if key in STORIES:
            self._close_chatter_card()
            self._play_test_animation("story:" + key, story_duration(key))
            return
        if key == "wind_down":self._play_test_animation("wind_down",sum(duration for _,duration in WIND_DOWN_SEQUENCE))
        elif key == "groom":self._play_test_animation("groom",sum(duration for _,duration in GROOM_SEQUENCE))
        elif key == "feed":self.feed_panda()
        elif key in ("fetch", "chase_ball", "catch_ball"):return
        elif key == "log":self._play_test_animation("log_play",scene_duration(self.scene_manifest["log"]))
        elif key == "meditate":self._play_test_animation("meditate",scene_duration(self.scene_manifest["meditate"]))
        elif key == "peekaboo":
            self._play_test_animation("peekaboo_pillar",scene_duration(self.scene_manifest["peekaboo"]))
            self._resize_anchored(360,SMALL_HEIGHT)
        elif key == "water":self.show_prompt()
        elif key == "watch":self.show_reminders()
        elif key == "movement":
            self._show_general_alert("Time to move!", "Move with your panda", "movement")
        elif key in ("cursor_follow","cursor_avoid"):
            self._close_chatter_card()
            self.idle_mood="";self.idle_mood_until=None;self.current_action=None
            self.cursor_session_kind="Follow" if key=="cursor_follow" else "Avoid"
            self.cursor_session_until=datetime.now()+timedelta(seconds=30)
            self.motion_mode="idle";self.next_cursor_reaction=datetime.now()
        else:self._play_pack_animation(key)

    def _draw_pack_animation(self, key: str, elapsed: float) -> None:
        y = PET_CENTER_Y
        if key == "jump":
            duration=self.pack_manifest[key]["frames"]*self.pack_manifest[key]["seconds_per_frame"]
            available = max(0, self.pet_y - self._screen_bounds()[1])
            y -= int(min(32, available)*math.sin(min(1.0,elapsed/duration)*math.pi))
        if key in ("sleep","snore_sleep"):
            y += int(math.sin(elapsed*1.8)*2)
        self.canvas.create_image(SMALL_WIDTH//2,y,image=self._pack_image(key,elapsed))
        if key in ("sleep","snore_sleep"):
            self.canvas.create_text(142,38,text="z Z",fill=PALETTE["muted"],font=("Segoe UI",10))

    def _load_settings(self) -> dict[str, object]:
        defaults: dict[str, object] = {
            "pet": "panda",
            "theme_mode": "Auto",
            "birthday": "",
            "theme_hemisphere": "Northern",
            "thanksgiving_region": "US",
            "theme_activity_enabled": True,
            "theme_effects_enabled": True,
            "pranks_enabled": True,
            "organic_schema": 1,
            "character_schema": 1,
            "night_enabled": True,
            "night_start": "22:00",
            "night_end": "07:00",
            "night_check_minutes": 20,
            "night_corner": "Nearest",
            "theme_activity_minutes": 20,
            "theme_enabled": list(PROP_KEYS),
            "festival_dates": {},
            "name": "Mochi",
            "wander": True,
            "sound": True,
            "hide_fullscreen": True,
            "cursor_games": False,
            "cursor_mode": "Off",
            "sleep_enabled": True,
            "roam_rest_seconds": 30,
            "sleep_after_minutes": 3,
            "yawn_after_seconds": 60,
            "auto_activity": "Organic routine",
            "walk_frame_ms": 180,
            "hunger_enabled": True,
            "hunger_minutes": 120,
            "routine_activities": list(ROUTINE_ACTIVITIES),
            "activity_minutes": 5,
            "personality": "Balanced",
            "home_x": None,
            "home_y": None,
            "movement_enabled": True,
            "movement_minutes": 60,
            "water_window_enabled": False,
            "water_start": "09:00",
            "water_end": "21:00",
            "pat_count": 0,
            "adopted_at": datetime.now().date().isoformat(),
        }
        try:
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                defaults.update(data)
        except (OSError, ValueError, TypeError):
            pass
        # This release enables the requested complete organic routine once.
        # Subsequent changes made in Behaviour are preserved by the schema flag.
        if defaults.get("organic_schema") != 1 or ('data' in locals() and isinstance(data, dict) and "organic_schema" not in data):
            old_mode = defaults.get("auto_activity")
            known_modes = ("Organic routine", "Gentle routine", "Selected routine", "Manual only", "Meditate", "Rub ears", "Wash face", "Belly scratch", "Stretch", "Sleep", "Yawn and stretch", "Side roll", *ACTIVITY_LABELS.values())
            if isinstance(old_mode, str) and old_mode in known_modes:
                defaults["auto_activity"] = "Organic routine"
                defaults["routine_activities"] = list(ROUTINE_ACTIVITIES)
                defaults["pranks_enabled"] = True
            defaults["organic_schema"] = 1
        defaults["night_enabled"] = bool(defaults.get("night_enabled", True))
        for key, fallback in (("night_start", "22:00"), ("night_end", "07:00")):
            try:
                defaults[key] = parse_water_clock(defaults[key])
            except (ValueError, TypeError):
                defaults[key] = fallback
        try:
            defaults["night_check_minutes"] = max(10, min(60, int(defaults["night_check_minutes"])))
        except (ValueError, TypeError):
            defaults["night_check_minutes"] = 20
        if defaults.get("night_corner") not in ("Nearest", "Bottom left", "Bottom right"):
            defaults["night_corner"] = "Nearest"
        defaults["water_window_enabled"] = bool(defaults.get("water_window_enabled", False))
        for key, fallback in (("water_start", "09:00"), ("water_end", "21:00")):
            try:
                defaults[key] = parse_water_clock(defaults[key])
            except ValueError:
                defaults[key] = fallback
        if defaults.get("theme_mode") not in ("Auto", *THEMES):
            defaults["theme_mode"] = "Auto"
        try:
            defaults["birthday"] = valid_birthday(defaults.get("birthday", ""))
        except ValueError:
            defaults["birthday"] = ""
        if defaults.get("theme_hemisphere") not in ("Northern", "Southern"):
            defaults["theme_hemisphere"] = "Northern"
        if defaults.get("thanksgiving_region") not in ("US", "Canada"):
            defaults["thanksgiving_region"] = "US"
        enabled = defaults.get("theme_enabled")
        defaults["theme_enabled"] = [key for key in enabled if isinstance(key,str) and key in PROP_KEYS] if isinstance(enabled,list) else list(PROP_KEYS)
        try:
            defaults["theme_activity_minutes"] = max(5,min(120,int(defaults.get("theme_activity_minutes",20))))
        except (TypeError,ValueError):
            defaults["theme_activity_minutes"] = 20
        defaults["theme_activity_enabled"] = bool(defaults.get("theme_activity_enabled", True))
        defaults["festival_dates"] = normalize_custom_dates(defaults.get("festival_dates"))
        defaults["pranks_enabled"] = defaults.get("pranks_enabled") is True
        defaults["pet"] = "panda"
        name = str(defaults.get("name", "Mochi")).strip()[:18]
        defaults["name"] = name or "Mochi"
        personality = str(defaults.get("personality", "Balanced"))
        if personality not in ("Calm", "Balanced", "Playful"):
            defaults["personality"] = "Balanced"
        for key in (
            "wander",
            "sound",
            "hide_fullscreen",
            "movement_enabled",
        ):
            defaults[key] = bool(defaults.get(key, True))
        try:
            movement_minutes = int(defaults.get("movement_minutes", 60))
        except (TypeError, ValueError):
            movement_minutes = 60
        defaults["movement_minutes"] = max(15, min(180, movement_minutes))
        try:
            defaults["pat_count"] = max(0, int(defaults.get("pat_count", 0)))
        except (TypeError, ValueError):
            defaults["pat_count"] = 0
        try:
            datetime.fromisoformat(str(defaults.get("adopted_at", "")))
        except ValueError:
            defaults["adopted_at"] = datetime.now().date().isoformat()
        defaults["cursor_games"] = bool(defaults.get("cursor_games", False))
        defaults["sleep_enabled"] = bool(defaults.get("sleep_enabled", True))
        for key, default, low, high in (("roam_rest_seconds",30,30,600), ("sleep_after_minutes",3,2,60), ("yawn_after_seconds",60,30,120), ("activity_minutes",5,1,60)):
            try:
                defaults[key] = max(low, min(high, int(defaults[key])))
            except (ValueError, TypeError):
                defaults[key] = default
        try:
            defaults["walk_frame_ms"] = max(100,min(300,int(defaults.get("walk_frame_ms",180))))
        except (ValueError,TypeError):
            defaults["walk_frame_ms"] = 180
        defaults["hunger_enabled"] = bool(defaults.get("hunger_enabled",True))
        try:
            defaults["hunger_minutes"] = max(15,min(360,int(defaults.get("hunger_minutes",120))))
        except (ValueError,TypeError):
            defaults["hunger_minutes"] = 120
        selected = defaults.get("routine_activities",list(GENTLE_ACTIVITIES))
        defaults["routine_activities"] = list(dict.fromkeys(ACTIVITY_ALIASES.get(key,key) for key in selected if isinstance(key,str) and ACTIVITY_ALIASES.get(key,key) in ROUTINE_ACTIVITIES)) if isinstance(selected,list) else list(GENTLE_ACTIVITIES)
        if ('data' in locals() and isinstance(data, dict)
                and data.get("character_schema") != 1
                and defaults["auto_activity"] == "Organic routine"
                and set(ROUTINE_ACTIVITIES).difference(STORIES).issubset(defaults["routine_activities"])):
            # Extend the old complete-default pool exactly once. A later
            # unchecked story or Manual-only selection remains the user's choice.
            defaults["routine_activities"] += [key for key in STORIES if key not in defaults["routine_activities"]]
        defaults["character_schema"] = 1
        if defaults.get("cursor_mode") not in ("Off","Follow","Avoid"):
            defaults["cursor_mode"] = "Off"
        old = str(defaults["auto_activity"])
        defaults["auto_activity"] = old
        old_labels={"Rub ears":"groom", "Wash face":"groom", "Belly scratch":"groom", "Stretch":"wind_down", "Sleep":"wind_down", "Yawn and stretch":"wind_down", "Side roll":"side_roll", "Play on log":"log"}
        if old in old_labels:
            defaults["auto_activity"] = ACTIVITY_LABELS[old_labels[old]]
        for key,metadata in self.pack_manifest.items():
            if metadata["label"].casefold() == str(old).casefold():
                canonical=ACTIVITY_ALIASES.get(key,key)
                defaults["auto_activity"] = ACTIVITY_LABELS[canonical] if canonical in ROUTINE_ACTIVITIES else "Manual only"
                break
        allowed=("Manual only","Organic routine","Gentle routine","Selected routine","Meditate") + tuple(ACTIVITY_LABELS[key] for key in ROUTINE_ACTIVITIES)
        if defaults["auto_activity"] not in allowed:
            defaults["auto_activity"] = "Manual only"
        return defaults

    def _save_settings(self) -> None:
        data = {
            "pet": self.pet_type.get(),
            "name": self.pet_name.get().strip()[:18] or "Mochi",
            "wander": self.roam_enabled.get(),
            "sound": self.sound_enabled.get(),
            "hide_fullscreen": self.hide_fullscreen.get(),
            "cursor_games": self.cursor_mode.get() != "Off",
            "cursor_mode": self.cursor_mode.get(),
            "organic_schema": 1,
            "character_schema": 1,
            "night_enabled": self.night_enabled.get(),
            "night_start": self.night_start.get(),
            "night_end": self.night_end.get(),
            "night_check_minutes": self.night_check_minutes.get(),
            "night_corner": self.night_corner.get(),
            "sleep_enabled": self.sleep_enabled.get(),
            "roam_rest_seconds": self.roam_rest_seconds.get(),
            "sleep_after_minutes": self.sleep_after_minutes.get(),
            "yawn_after_seconds": self.yawn_after_seconds.get(),
            "auto_activity": self.auto_activity.get(),
            "activity_minutes": self.activity_minutes.get(),
            "walk_frame_ms": self.walk_frame_ms.get(),
            "hunger_enabled": self.hunger_enabled.get(),
            "hunger_minutes": self.hunger_minutes.get(),
            "routine_activities": [key for key,enabled in self.routine_enabled.items() if enabled.get()],
            "pranks_enabled": self.pranks_enabled.get(),
            "personality": self.personality.get(),
            "theme_mode": self.theme_mode.get(),
            "birthday": self.birthday.get(),
            "theme_hemisphere": self.theme_hemisphere.get(),
            "thanksgiving_region": self.thanksgiving_region.get(),
            "theme_activity_enabled": self.theme_activity_enabled.get(),
            "theme_effects_enabled": self.theme_effects_enabled.get(),
            "theme_activity_minutes": self.theme_activity_minutes.get(),
            "theme_enabled": [key for key, value in self.theme_enabled.items() if value.get()],
            "festival_dates": self.settings.get("festival_dates", {}),
            "home_x": self.settings.get("home_x"),
            "home_y": self.settings.get("home_y"),
            "movement_enabled": self.movement_enabled.get(),
            "movement_minutes": self.movement_minutes.get(),
            "water_window_enabled": self.water_window_enabled.get(),
            "water_start": self.water_start.get(),
            "water_end": self.water_end.get(),
            "pat_count": self.pat_count,
            "adopted_at": self.adopted_at,
        }
        try:
            self.settings_path.write_text(
                json.dumps(data, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _initialize_database(self) -> None:
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.execute("PRAGMA busy_timeout = 3000")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS water_entries
                (
                    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at TEXT NOT NULL,
                    millilitres INTEGER NOT NULL CHECK (millilitres > 0)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS personal_reminders
                (
                    reminder_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    due_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'scheduled',
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_personal_reminders_due
                ON personal_reminders(status, due_at)
                """
            )
            # Normalize existing offset-bearing reminders before lexical SQL ordering.
            for reminder_id, due_at in connection.execute("SELECT reminder_id,due_at FROM personal_reminders").fetchall():
                try:
                    normalized = datetime.fromisoformat(due_at).astimezone(timezone.utc).isoformat(timespec="seconds")
                except (ValueError, TypeError):
                    continue
                if normalized != due_at:
                    connection.execute("UPDATE personal_reminders SET due_at=? WHERE reminder_id=?",(normalized,reminder_id))

    def _write_pid(self) -> None:
        try:
            (self.settings_path.parent / "water_puppy.pid").write_text(
                str(os.getpid()),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _place_bottom_right(self) -> None:
        left, top, right, bottom = self._screen_bounds()
        saved_x = self.settings.get("home_x")
        saved_y = self.settings.get("home_y")
        if isinstance(saved_x, int) and isinstance(saved_y, int):
            x = max(left, min(saved_x, right - SMALL_WIDTH))
            y = max(top, min(saved_y, bottom - SMALL_HEIGHT))
        else:
            x = max(left, right - SMALL_WIDTH)
            y = max(top, bottom - SMALL_HEIGHT)
        self.pet_x = float(x)
        self.pet_y = float(y)
        self._move_root(x, y)

    def _screen_bounds(self) -> tuple[int, int, int, int]:
        if os.name == "nt":
            user32 = ctypes.windll.user32
            left = int(user32.GetSystemMetrics(76))
            top = int(user32.GetSystemMetrics(77))
            width = int(user32.GetSystemMetrics(78))
            height = int(user32.GetSystemMetrics(79))
            if width > 0 and height > 0:
                return left, top, left + width, top + height
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _apply_pet_window_style(self) -> None:
        self._apply_tool_window_style(self.root)

    def _apply_tool_window_style(self, window: tk.Misc) -> None:
        if os.name != "nt":
            return
        try:
            window.update_idletasks()
            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()
            get_style = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
            set_style = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
            get_style.restype = ctypes.c_ssize_t
            set_style.restype = ctypes.c_ssize_t
            extended_style = int(get_style(hwnd, -20))
            extended_style |= 0x00000080
            extended_style &= ~0x00040000
            set_style(hwnd, -20, extended_style)
            user32.SetWindowPos(
                hwnd,
                -1,
                0,
                0,
                0,
                0,
                0x0001 | 0x0002 | 0x0010 | 0x0020,
            )
        except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
            pass

    def _resize_anchored(self, width: int, height: int) -> None:
        self.root.update_idletasks()
        offset_x, offset_y = getattr(self, "pet_canvas_offset", (0, 140 if self.height > SMALL_HEIGHT else 0))
        pet_x = self.root.winfo_x() + offset_x
        pet_y = self.root.winfo_y() + offset_y
        self.width = width
        self.height = height
        self.canvas.configure(width=width, height=height)
        self.pet_x = float(pet_x)
        self.pet_y = float(pet_y)
        self._move_root(pet_x, pet_y)
        # Rebuild the picture in the new coordinate system before Tk commits
        # the window resize. Waiting for the next tick exposes the old image
        # at the new window origin, producing a 140px jump or disappearance.
        self._draw()
        self.root.update_idletasks()

    def _build_menu(self) -> None:
        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(
            label="Open Panda Home",
            command=self.show_history,
        )
        self.menu.add_separator()
        self.menu.add_checkbutton(
            label="Enable roaming",
            variable=self.roam_enabled,
            command=self._toggle_roaming,
        )
        self.menu.add_command(label="Ask for water now", command=self.show_prompt)
        self.menu.add_command(
            label="Pause water reminders for 1 hour",
            command=self.pause_reminders,
        )
        self.menu.add_command(
            label="Resume water reminders",
            command=self.resume_reminders,
        )
        self.menu.add_command(
            label="Add personal reminder",
            command=self.show_reminders,
        )
        self.menu.add_separator()
        self.menu.add_command(label="Exit Water Panda", command=self.close)

    def _play_test_animation(self, mood: str, seconds: float) -> None:
        if self.prompt_visible or self.active_alert_kind or self.state == "sad":
            return
        now = datetime.now()
        self.state = "normal"
        self.motion_mode = "idle"
        self.current_action = None
        self.pending_edge_action = None
        self.idle_mood = mood
        self.idle_mood_started_at = now
        self.idle_mood_until = now + timedelta(seconds=seconds)
        self.action_sequence_stage = -1
        if mood in ("jump","pack:jump"):
            self._close_chatter_card()
            self._resize_anchored(SMALL_WIDTH,PROMPT_HEIGHT)

    def _test_walk_across_screen(self) -> None:
        if self.prompt_visible or self.dragging:
            return
        left, _top, right, _bottom = self._screen_bounds()
        midpoint = left + ((right - left) // 2)
        if self.pet_x < midpoint:
            self.target_x = float(right - SMALL_WIDTH)
            self.walk_direction = "right"
        else:
            self.target_x = float(left)
            self.walk_direction = "left"
        self.target_y = self.pet_y
        self.walk_speed = 2.8
        self.pending_edge_action = None
        self.current_action = None
        self.idle_mood = ""
        self.motion_mode = "walking"

    def _test_bored_at_edge(self) -> None:
        if self.prompt_visible or self.dragging:
            return
        self.idle_mood = ""
        self.current_action = None
        self.pending_edge_action = "bored_edge"
        self._choose_edge_destination()
        left,top,right,bottom=self._screen_bounds()
        self.target_x=float(left if self.pet_x<(left+right)/2 else right-SMALL_WIDTH)
        self.target_y=max(top,min(self.pet_y,bottom-SMALL_HEIGHT))
        self.walk_direction="left" if self.target_x<self.pet_x else "right"
        self.bored_walk_started=time.monotonic()

    def _bind_events(self) -> None:
        self.canvas.bind("<ButtonPress-1>", self._start_drag)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._end_drag)
        self.canvas.bind("<Button-3>", self._show_menu)
        self.canvas.bind("<Double-Button-1>", lambda _event: self.show_history())
        self.canvas.bind("<Enter>", self._mouse_enter)
        self.canvas.bind("<Leave>", self._mouse_leave)

    def _start_drag(self, event: tk.Event) -> None:
        if "answer_button" in self.canvas.gettags("current"):
            return
        if self.hungry and not self.prompt_visible and not self.active_alert_kind:
            self.feed_panda()
            return
        self.dragging = True
        self.drag_moved = False
        self.motion_mode = "idle"
        self.current_action = None
        self.pending_edge_action = None
        self.idle_mood = ""
        self.idle_mood_until = None
        self.drag_offset_x = event.x
        self.drag_offset_y = event.y
        self.drag_start_root = (event.x_root, event.y_root)
        self.drag_start_pet = (self.pet_x, self.pet_y)
        self.drag_samples = [(datetime.now(), int(self.pet_x), int(self.pet_y))]

    def _drag(self, event: tk.Event) -> None:
        if "answer_button" in self.canvas.gettags("current"):
            return
        x = self.drag_start_pet[0] + event.x_root - self.drag_start_root[0]
        y = self.drag_start_pet[1] + event.y_root - self.drag_start_root[1]
        left, top, right, bottom = self._screen_bounds()
        x = max(left, min(x, right - SMALL_WIDTH))
        y = max(top, min(y, bottom - SMALL_HEIGHT))
        if math.hypot(
            event.x_root - self.drag_start_root[0],
            event.y_root - self.drag_start_root[1],
        ) > 5:
            self.drag_moved = True
        self.pet_x = float(x)
        self.pet_y = float(y)
        self.drag_samples.append((datetime.now(), int(x), int(y)))
        self.drag_samples = self.drag_samples[-6:]
        self._move_root(self.pet_x, self.pet_y)

    def _end_drag(self, _event: tk.Event) -> None:
        if not self.dragging:
            return
        self.dragging = False
        offset_x, offset_y = getattr(self, "pet_canvas_offset", (0, 140 if self.height > SMALL_HEIGHT else 0))
        self.pet_x = float(self.root.winfo_x() + offset_x)
        self.pet_y = float(self.root.winfo_y() + offset_y)
        if self.drag_moved:
            self.settings["home_x"] = int(self.pet_x)
            self.settings["home_y"] = int(self.pet_y)
            self._save_settings()
            if not self.prompt_visible and not self.active_alert_kind:
                self._close_chatter_card()
            if len(self.drag_samples) >= 2 and not self.prompt_visible and not self.active_alert_kind:
                first_time, first_x, first_y = self.drag_samples[0]
                last_time, last_x, last_y = self.drag_samples[-1]
                elapsed = max(0.05, (last_time - first_time).total_seconds())
                self.velocity_x = max(
                    -14.0,
                    min(14.0, ((last_x - first_x) / elapsed) * 0.045),
                )
                self.velocity_y = max(
                    -16.0,
                    min(12.0, ((last_y - first_y) / elapsed) * 0.045),
                )
                self.motion_mode = "falling"
        self.idle_until = datetime.now() + timedelta(seconds=2)
        if not self.drag_moved:
            self._pet_reaction()

    def _show_menu(self, event: tk.Event) -> None:
        if not self.prompt_visible and not self.active_alert_kind:
            self._close_chatter_card()
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def _context_menu_active(self) -> bool:
        try:
            return bool(self.menu.winfo_ismapped() or windows_menu_active())
        except (AttributeError, tk.TclError):
            return False

    def start_fetch(self) -> None:
        if self.prompt_visible or self.active_alert_kind or self.dragging or self.state != "normal":
            self._show_chatter("After this reminder, promise!", seconds=3)
            return
        try:
            pointer_x, pointer_y = self.root.winfo_pointerxy()
        except tk.TclError:
            return
        left, top, right, bottom = self._screen_bounds()
        target_x = max(left, min(pointer_x - SMALL_WIDTH // 2, right - SMALL_WIDTH))
        target_y = self.pet_y
        if math.hypot(target_x - self.pet_x, target_y - self.pet_y) < 90:
            target_x = max(left, min(target_x + 180, right - SMALL_WIDTH))
        self.fetch_origin = (self.pet_x, self.pet_y)
        self.target_x = float(target_x)
        self.target_y = float(target_y)
        self.walk_direction = "right" if self.target_x >= self.pet_x else "left"
        self.walk_speed = 7.5
        self.motion_mode = "fetch_out"
        self.current_action = None
        self.idle_mood = ""
        self.idle_mood_until = None
        self._show_chatter("Ball spotted! I’m on it!", seconds=2.5)

    def _change_pet(self) -> None:
        self._save_settings()
        self.motion_mode = "idle"
        self.current_action = None
        self.idle_until = datetime.now() + timedelta(seconds=1)
        self._draw()

    def _toggle_roaming(self) -> None:
        self._save_settings()
        self.tray.roaming_enabled = self.roam_enabled.get()
        self.motion_mode = "idle"
        self.current_action = None
        offset_x, offset_y = getattr(self, "pet_canvas_offset", (0, 140 if self.height > SMALL_HEIGHT else 0))
        self.pet_x = float(self.root.winfo_x() + offset_x)
        self.pet_y = float(self.root.winfo_y() + offset_y)
        self.idle_until = datetime.now() + timedelta(seconds=1)

    def _settings_changed(self) -> None:
        self._save_settings()

    def _movement_settings_changed(self) -> None:
        minutes = max(15, min(180, int(self.movement_minutes.get())))
        self.movement_minutes.set(minutes)
        self.next_movement_reminder = datetime.now() + timedelta(
            minutes=minutes
        )
        self._save_settings()

    def _mouse_enter(self, _event: tk.Event) -> None:
        self.hovering = True
        if not getattr(self,"cursor_session_kind","") and not (hasattr(self,"cursor_mode") and self.cursor_mode.get() == "Avoid") and not self._context_menu_active() and self.motion_mode == "idle" and self.state == "normal" and not self.prompt_visible and not self.active_alert_kind and not self.dragging and not self.idle_mood and not self.chatter_until:
            self._show_chatter(f"{self.pet_name.get()} ♡  Today {self.today_total_cache} ml", seconds=3.5)

    def _mouse_leave(self, _event: tk.Event) -> None:
        self.hovering = False

    def _system_idle_seconds(self) -> float:
        if os.name != "nt":
            return 0.0
        try:
            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

            info = LASTINPUTINFO()
            info.cbSize = ctypes.sizeof(info)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
                return 0.0
            ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
            elapsed_ms = (ctypes.windll.kernel32.GetTickCount64() - info.dwTime) & 0xFFFFFFFF
            return max(0.0, float(elapsed_ms) / 1000.0)
        except (AttributeError, OSError, ctypes.ArgumentError):
            return 0.0

    def _move_root(self, x: float, y: float) -> None:
        left, top, right, bottom = self._screen_bounds()
        expanded = self.height > SMALL_HEIGHT
        wide_scene = self.width > SMALL_WIDTH and not expanded
        x = max(left, min(x, right - (self.width if wide_scene else SMALL_WIDTH)))
        y = max(top, min(y, bottom - SMALL_HEIGHT))
        self.pet_x, self.pet_y = float(x), float(y)
        self.cloud_left = not wide_scene and self.width > SMALL_WIDTH and x + self.width > right
        self.cloud_below = expanded and y - 140 < top
        root_x = x - (180 if self.cloud_left else 0)
        root_y = y - (140 if expanded and not self.cloud_below else 0)
        root_x = max(left, min(root_x, right - self.width))
        root_y = max(top, min(root_y, bottom - self.height))
        self.pet_canvas_offset = (x - root_x, y - root_y)
        self.root.geometry(f"{self.width}x{self.height}{int(root_x):+d}{int(root_y):+d}")
        # Tk negative geometry means distance from the right/bottom edge.
        # Win32 takes absolute coordinates, including a monitor left of primary.
        if os.name == "nt" and (root_x < 0 or root_y < 0):
            user32 = ctypes.windll.user32
            user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            user32.GetAncestor.restype = ctypes.c_void_p
            user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            self.root.update_idletasks()
            hwnd = user32.GetAncestor(self.root.winfo_id(), 2)
            user32.SetWindowPos(hwnd, None, int(root_x), int(root_y), self.width, self.height, 0x0014)

    def reset_timer(self) -> None:
        self.next_reminder = datetime.now() + timedelta(
            minutes=REMINDER_MINUTES
        )
        self.prompt_visible = False
        self._clear_attention()
        self.state = "normal"
        self.happy_until = None
        self.motion_mode = "idle"
        self.current_action = None
        self.idle_until = datetime.now() + timedelta(seconds=2)
        self._resize_anchored(SMALL_WIDTH, SMALL_HEIGHT)

    def pause_reminders(self) -> None:
        self.reminders_paused_until = datetime.now() + timedelta(hours=1)
        self.water_prompt_deferred = False
        self.next_reminder = self.reminders_paused_until
        self.prompt_visible = False
        self._clear_attention()
        self.state = "normal"
        if not self.active_alert_kind:
            self._resize_anchored(SMALL_WIDTH, SMALL_HEIGHT)
        self._show_chatter("Quiet time for 1 hour 🌙", seconds=5)

    def resume_reminders(self) -> None:
        self.reminders_paused_until = None
        self.next_reminder = datetime.now() + timedelta(
            minutes=REMINDER_MINUTES
        )
        self._show_chatter("I’m back on sip duty!", seconds=4)

    def _water_window_active(self, now: datetime) -> bool:
        if not hasattr(self, "water_window_enabled") or not self.water_window_enabled.get():
            return True
        try:
            return water_window_contains(now, self.water_start.get(), self.water_end.get())
        except ValueError:
            return False

    def _water_schedule_settings_changed(self) -> None:
        try:
            start, end = parse_water_clock(self.water_start.get()), parse_water_clock(self.water_end.get())
        except ValueError as error:
            self.water_schedule_feedback.set(str(error))
            return
        self.water_start.set(start)
        self.water_end.set(end)
        self.water_schedule_feedback.set("Saved. Same start/end means all day; overnight ranges work too.")
        self._save_settings()
        now = datetime.now()
        self.next_reminder = now + timedelta(minutes=REMINDER_MINUTES)
        self._enforce_water_window(now)

    def _enforce_water_window(self, now: datetime) -> None:
        if self._water_window_active(now):
            return
        if getattr(self, "prompt_visible", False) and not getattr(self, "water_prompt_manual", False):
            self.prompt_visible = False
            self.state = "normal"
            self._clear_attention()
            self._resize_anchored(SMALL_WIDTH, SMALL_HEIGHT)
        try:
            next_start = next_water_window_time(now, self.water_start.get(), self.water_end.get())
            self.next_reminder = max(self.next_reminder, next_start)
        except ValueError:
            pass

    def show_prompt(self, *, automatic: bool = False) -> None:
        if hasattr(self,"desktop_effects"):self.desktop_effects.stop()
        if self.active_alert_kind:
            return
        if automatic and not self._water_window_active(datetime.now()):
            self.state = "normal"
            self._enforce_water_window(datetime.now())
            return
        self.water_prompt_manual = not automatic
        self._close_chatter_card()
        if not self.prompt_visible:
            self._resize_anchored(PROMPT_WIDTH, PROMPT_HEIGHT)
        self.prompt_visible = True
        self.state = "asking"
        self.water_prompt_text = random.choice(WATER_PROMPTS)
        self.happy_until = None
        self.motion_mode = "idle"
        self.current_action = None
        self.pending_edge_action = None
        self.idle_mood = ""
        self.idle_mood_until = None
        self.root.deiconify()
        self.was_hidden_for_fullscreen = False
        self.root.lift()
        self._begin_attention()
        self._play_reminder_sound()

    def _play_reminder_sound(self) -> None:
        if not self.sound_enabled.get() or os.name != "nt":
            return
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except (ImportError, RuntimeError):
            pass

    def _show_chatter(self, text: str, seconds: float = 4.0) -> None:
        self.chatter_text = " ".join(text.split())
        self.chatter_until = datetime.now() + timedelta(seconds=seconds)
        self._show_chatter_card()

    def _show_chatter_card(self) -> None:
        if self.prompt_visible or self.active_alert_kind:
            return
        self._resize_anchored(PROMPT_WIDTH, PROMPT_HEIGHT)

    def _render_chatter_card(self) -> None:
        if not self.chatter_text:
            return
        self._cloud_shape(self.canvas, 194, 12, 350, 112, PALETTE["cream"], "#E0D4ED")
        self.canvas.create_oval(179, 123, 191, 135, fill=PALETTE["cream"], outline="#E0D4ED", tags=("cloud", "cloud_tail"))
        self.canvas.create_oval(167, 142, 175, 150, fill=PALETTE["cream"], outline="#E0D4ED", tags=("cloud", "cloud_tail"))
        cloud_font = tkfont.Font(family="Segoe UI",size=-15)
        message = fit_cloud_text(self.chatter_text,cloud_font.measure,126,4)
        self.canvas.create_text(272, 61, tags=("cloud", "cloud_content"), text=message, width=126,
                                fill=PALETTE["ink"], font=("Segoe UI", -15), justify="center")

    def _position_chatter_card(self) -> None:
        # Chatter shares the pet canvas, so dragging moves both together.
        pass

    def _close_chatter_card(self) -> None:
        self.chatter_window = None
        self.chatter_canvas = None
        self.chatter_until = None
        self.chatter_text = ""
        if not self.prompt_visible and not self.active_alert_kind:
            self._resize_anchored(SMALL_WIDTH, SMALL_HEIGHT)

    def _begin_attention(self) -> None:
        now = datetime.now()
        self.attention_started_at = now
        self.attention_stage = 0
        self.next_attention_nudge = now + timedelta(seconds=6)
        self.attention_sound_played = False

    def _clear_attention(self) -> None:
        self.attention_started_at = None
        self.attention_stage = 0
        self.next_attention_nudge = None
        self.attention_sound_played = False

    def _update_attention_behavior(self, now: datetime) -> None:
        alert_active = bool(self.active_alert_kind)
        if not self.prompt_visible and not alert_active:
            if self.attention_started_at is not None:
                self._clear_attention()
            return
        if self.attention_started_at is None:
            self._begin_attention()

        elapsed = (now - self.attention_started_at).total_seconds()
        new_stage = 2 if elapsed >= 16 else 1 if elapsed >= 6 else 0
        if new_stage != self.attention_stage:
            self.attention_stage = new_stage
            self.root.deiconify()
            self.root.lift()
            if alert_active and self.alert_window is not None:
                self.alert_window.lift()
            if new_stage == 2 and not self.attention_sound_played:
                self._play_reminder_sound()
                self.attention_sound_played = True

        if self.next_attention_nudge and now >= self.next_attention_nudge:
            self.root.lift()
            if alert_active and self.alert_window is not None:
                self.alert_window.lift()
            interval = 12 if self.attention_stage >= 2 else 10
            self.next_attention_nudge = now + timedelta(seconds=interval)

        if self.alert_pet_label is not None and self.alert_pet_label.winfo_exists():
            if "personal" in self.active_alert_kind:
                image_key = "watch"
            else:
                image_key = f"hula_{1 + (int(self.frame // 2) % 2)}"
            self.alert_pet_label.configure(image=self._image(image_key))
        if self.alert_icon_label is not None and self.alert_icon_label.winfo_exists():
            label = (
                "PERSONAL REMINDER"
                if "personal" in self.active_alert_kind
                else "MOVEMENT BREAK"
            )
            self.alert_icon_label.configure(text=label)

    def _pet_reaction(self) -> None:
        if self.prompt_visible or self.dragging:
            return
        self.motion_mode = "idle"
        self.current_action = None
        now = datetime.now()
        self.idle_mood = "nuzzle"
        self.idle_mood_started_at = now
        self.idle_mood_until = now + timedelta(seconds=2.4)
        self.action_sequence_stage = -1
        self.pat_count += 1
        self._save_settings()
        milestone_lines = {
            5: "Five pats! We’re officially pals!",
            20: "Twenty pats… panda adores you!",
            50: "Fifty pats! Best-friend status ✦",
            100: "One hundred pats. Panda heart = full!",
        }
        if self.state == "sad":
            self._show_chatter("A sip would cheer me up…", seconds=4)
        elif self.pat_count in milestone_lines:
            self._show_chatter(milestone_lines[self.pat_count], seconds=5)
        else:
            self._show_chatter(
                random.choice(PET_REACTIONS[self.pet_type.get()]),
                seconds=3.5,
            )
            for index in range(7):
                self.particles.append(
                    {
                        "x": float(45 + random.randint(0, 28)),
                        "y": float(63 + random.randint(-5, 15)),
                        "vx": random.uniform(-0.45, 0.45),
                        "vy": random.uniform(-1.25, -0.65),
                        "life": float(20 + index * 2),
                        "kind": random.choice(("heart", "heart", "sparkle", "leaf")),
                    }
                )
        self.particles = self.particles[-28:]
        self._refresh_memory_label()

    def _memory_text(self) -> str:
        try:
            adopted_date = datetime.fromisoformat(self.adopted_at).date()
        except ValueError:
            adopted_date = datetime.now().date()
        days_together = max(1, (datetime.now().date() - adopted_date).days + 1)
        return f"Together {days_together} day{'s' if days_together != 1 else ''}  ·  {self.pat_count} panda pats"

    def _refresh_memory_label(self) -> None:
        if self.memories_label is not None and self.memories_label.winfo_exists():
            self.memories_label.configure(text=self._memory_text())

    def record_water(
        self,
        millilitres: int,
        _event: tk.Event | None = None,
    ) -> None:
        if not self.prompt_visible:
            return

        recorded_at = datetime.now().astimezone().isoformat(
            timespec="seconds"
        )
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO water_entries (recorded_at, millilitres)
                VALUES (?, ?)
                """,
                (recorded_at, millilitres),
            )

        self.last_logged_amount = millilitres
        self.today_total_cache += millilitres
        self.prompt_visible = False
        self._clear_attention()
        self.state = "normal"
        self.idle_mood = "bow"
        self.idle_mood_started_at = datetime.now()
        self.idle_mood_until = datetime.now() + timedelta(seconds=4)
        self._resize_anchored(SMALL_WIDTH, SMALL_HEIGHT)
        self._show_chatter("Thank you for taking care of yourself!", seconds=4)
        self.happy_until = datetime.now() + timedelta(seconds=6)
        self.motion_mode = "idle"
        self.current_action = None
        self.next_reminder = datetime.now() + timedelta(
            minutes=REMINDER_MINUTES
        )
        particle_count = {100: 5, 200: 8, 300: 12}.get(millilitres, 6)
        for _ in range(particle_count):
            self.particles.append(
                {
                    "x": float(38 + random.randint(0, 40)),
                    "y": float(72 + random.randint(-8, 22)),
                    "vx": random.uniform(-0.8, 0.8),
                    "vy": random.uniform(-1.5, -0.7),
                    "life": float(random.randint(18, 34)),
                    "kind": random.choice(("droplet", "sparkle", "heart")),
                }
            )
        self.particles = self.particles[-32:]
        self._refresh_history()

    def _build_reminder_tab(self, parent: ttk.Frame) -> None:
        ttk.Label(
            parent,
            text="Add a personal reminder",
            style="CardTitle.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            parent,
            text="Your panda will pop up at the selected date and time.",
            style="CardSub.TLabel",
        ).pack(anchor="w", pady=(2, 12))

        form = ttk.Frame(parent, style="Studio.TFrame")
        form.pack(fill="x")
        ttk.Label(form, text="What should I remind you about?").grid(
            row=0, column=0, columnspan=3, sticky="w"
        )
        title_entry = ttk.Entry(
            form,
            textvariable=self.reminder_title_var,
            width=50,
        )
        title_entry.grid(
            row=1,
            column=0,
            columnspan=3,
            sticky="ew",
            pady=(4, 10),
        )

        ttk.Label(form, text="Date").grid(row=2, column=0, sticky="w")
        ttk.Label(form, text="Time").grid(row=2, column=1, sticky="w", padx=(10, 0))
        now = datetime.now()
        date_values: list[str] = []
        self.date_display_to_iso = {}
        for offset in range(181):
            day = now.date() + timedelta(days=offset)
            display = day.strftime("%a, %d %b %Y")
            if offset == 0:
                display = f"Today · {display}"
            elif offset == 1:
                display = f"Tomorrow · {display}"
            date_values.append(display)
            self.date_display_to_iso[display] = day.isoformat()
        if not self.reminder_date_var.get() in self.date_display_to_iso:
            self.reminder_date_var.set(date_values[0])
        date_box = ttk.Combobox(
            form,
            textvariable=self.reminder_date_var,
            values=date_values,
            state="readonly",
            width=27,
        )
        date_box.grid(row=3, column=0, sticky="ew", pady=(4, 12))
        time_entry = ttk.Entry(
            form,
            textvariable=self.reminder_time_var,
            width=14,
        )
        time_entry.grid(row=3, column=1, sticky="ew", padx=(10, 0), pady=(4, 12))
        ttk.Button(
            form,
            text="Add reminder",
            style="Accent.TButton",
            command=self.add_personal_reminder,
        ).grid(row=3, column=2, sticky="e", padx=(10, 0), pady=(4, 12))
        form.columnconfigure(0, weight=1)

        ttk.Label(
            parent,
            text="Try times like 1:00 PM or 13:00",
            style="CardSub.TLabel",
        ).pack(anchor="w", pady=(0, 14))
        ttk.Label(parent, textvariable=self.reminder_feedback_var, style="CardSub.TLabel", wraplength=440).pack(anchor="w", pady=(0,8))
        ttk.Label(
            parent,
            text="Upcoming reminders",
            style="CardTitle.TLabel",
        ).pack(anchor="w", pady=(0, 7))
        self.reminder_tree = ttk.Treeview(
            parent,
            columns=("title", "due"),
            show="headings",
            height=8,
        )
        self.reminder_tree.heading("title", text="Reminder")
        self.reminder_tree.heading("due", text="Date and time")
        self.reminder_tree.column("title", width=265, anchor="w")
        self.reminder_tree.column("due", width=190, anchor="w")
        self.reminder_tree.pack(fill="both", expand=True)
        reminder_controls = ttk.Frame(parent, style="Studio.TFrame")
        reminder_controls.pack(fill="x", pady=(8, 0))
        ttk.Button(
            reminder_controls,
            text="Delete selected",
            command=self.delete_selected_reminder,
        ).pack(side="left")

    def _parse_reminder_due(self) -> datetime:
        selected_date = self.date_display_to_iso.get(
            self.reminder_date_var.get()
        )
        if not selected_date:
            raise ValueError("Choose a valid date.")
        raw_time = self.reminder_time_var.get().strip().upper()
        parsed_time = None
        for time_format in ("%I:%M %p", "%I %p", "%H:%M"):
            try:
                parsed_time = datetime.strptime(raw_time, time_format).time()
                break
            except ValueError:
                continue
        if parsed_time is None:
            raise ValueError("Enter time as 1:00 PM or 13:00.")
        local_due = datetime.combine(
            datetime.fromisoformat(selected_date).date(),
            parsed_time,
        ).astimezone()
        if local_due <= datetime.now().astimezone():
            raise ValueError("The reminder time must be in the future.")
        return local_due.astimezone(timezone.utc)

    def add_personal_reminder(self) -> None:
        title = self.reminder_title_var.get().strip()
        if not title:
            self.reminder_feedback_var.set("Enter what the panda should remind you about.")
            return
        if len(title) > 120:
            self.reminder_feedback_var.set("Keep the reminder under 120 characters.")
            return
        try:
            due = self._parse_reminder_due()
        except ValueError as error:
            self.reminder_feedback_var.set(str(error))
            return
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO personal_reminders
                    (title, due_at, status, created_at)
                VALUES (?, ?, 'scheduled', ?)
                """,
                (
                    title,
                    due.isoformat(timespec="seconds"),
                    datetime.now().astimezone().isoformat(timespec="seconds"),
                ),
            )
        self.reminder_feedback_var.set("Reminder saved.")
        self.reminder_title_var.set("")
        self._refresh_reminders()
        self._show_chatter("Reminder saved! I won’t forget ✦", seconds=5)

    def delete_selected_reminder(self) -> None:
        if self.reminder_tree is None:
            return
        selected = self.reminder_tree.selection()
        if not selected:
            self.reminder_feedback_var.set("Select a reminder first.")
            return
        reminder_id = int(selected[0])
        if not messagebox.askyesno(
            "Delete reminder",
            "Delete the selected reminder?",
            parent=self.history_window or self.root,
        ):
            return
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                "DELETE FROM personal_reminders WHERE reminder_id = ?",
                (reminder_id,),
            )
        self._refresh_reminders()

    def _refresh_reminders(self) -> None:
        if self.reminder_tree is None or not self.reminder_tree.winfo_exists():
            return
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            rows = connection.execute(
                """
                SELECT reminder_id, title, due_at
                FROM personal_reminders
                WHERE status = 'scheduled'
                ORDER BY due_at, reminder_id
                LIMIT 100
                """
            ).fetchall()
        for item in self.reminder_tree.get_children():
            self.reminder_tree.delete(item)
        for reminder_id, title, due_at in rows:
            try:
                formatted_due = datetime.fromisoformat(due_at).astimezone().strftime(
                    "%a, %d %b · %I:%M %p"
                )
            except ValueError:
                formatted_due = due_at
            self.reminder_tree.insert(
                "",
                "end",
                iid=str(reminder_id),
                values=(title, formatted_due),
            )

    def snooze_water(self, _event: tk.Event | None = None) -> None:
        if not self.prompt_visible:
            return
        self.prompt_visible = False
        self._clear_attention()
        self.state = "normal"
        self.motion_mode = "idle"
        self.current_action = None
        self.next_reminder = datetime.now() + timedelta(minutes=10)
        self._resize_anchored(SMALL_WIDTH, SMALL_HEIGHT)
        self._show_chatter("Okay, another sip check in 10 minutes.", seconds=4)

    def answer_not_yet(self, _event: tk.Event | None = None) -> None:
        if not self.prompt_visible:
            return
        self.prompt_visible = False
        self._clear_attention()
        self.state = "sad"
        self.sad_until = datetime.now() + timedelta(seconds=WATER_DECLINE_SECONDS)
        self.happy_until = None
        self.motion_mode = "idle"
        self.current_action = None
        self.next_reminder = datetime.now() + timedelta(
            minutes=REMINDER_MINUTES
        )
        self._resize_anchored(SMALL_WIDTH, SMALL_HEIGHT)
        self._show_chatter("Okay, a little later.", seconds=WATER_DECLINE_SECONDS)

    def _update_water_response(self, now: datetime) -> None:
        if self.state == "sad" and getattr(self, "sad_until", None) and now >= self.sad_until:
            self.state = "normal"
            self.sad_until = None
            self.motion_mode = "idle"
            self.idle_until = now + timedelta(seconds=self.roam_rest_seconds.get())

    def _tick(self) -> None:
        if self._context_menu_active():
            self._draw()
            self.root.after(ACTIVE_TICK_MILLISECONDS, self._tick)
            return
        now = datetime.now()
        if getattr(self, "manual_motion_until", None) and now >= self.manual_motion_until:
            self.manual_motion_until = None
        self._update_water_response(now)
        if now.date() != self.cache_date:
            self.cache_date = now.date()
            self.today_total_cache = self._today_total()
        paused = (
            self.reminders_paused_until is not None
            and now < self.reminders_paused_until
        )
        if self.reminders_paused_until and not paused:
            self.reminders_paused_until = None

        self._enforce_water_window(now)
        if not paused and not self.active_alert_kind and not self.prompt_visible and now >= self.next_reminder and self._water_window_active(now):
            self.show_prompt(automatic=True)

        if (now - self.last_schedule_check).total_seconds() >= 10:
            self.last_schedule_check = now
            self._check_scheduled_reminders(now)

        if (
            self.state == "happy"
            and self.happy_until
            and now >= self.happy_until
        ):
            self.state = "normal"
            self.happy_until = None
            self.idle_until = now + timedelta(seconds=1)

        self._update_night_behavior(now)
        if not self.active_alert_kind:
            self._update_inactivity_behavior(now)
        self._check_theme_activity(now)
        if self._studio_is_open():
            self._refresh_theme_activities()
        self._update_hunger(now)
        self._update_idle_mood(now)
        self._check_cursor_reaction(now)
        self._update_attention_behavior(now)

        if (
            self.state == "normal"
            and not self._context_menu_active()
            and not self.active_alert_kind
            and not self.prompt_visible
            and not self.chatter_until
            and not self.idle_mood
            and not self._studio_is_open()
            and (
                self.roam_enabled.get()
                or self.motion_mode in (
                    "walking",
                    "action",
                    "falling",
                    "escaping",
                    "fetch_out",
                    "fetch_pickup",
                    "fetch_return",
                    "fetch_offer",
                )
            )
        ):
            self._update_roaming(now)

        if (
            self.state == "normal"
            and not self.prompt_visible
            and not self.active_alert_kind
            and self.motion_mode == "idle"
            and not self.idle_mood
            and now >= self.next_chatter
        ):
            self._show_chatter(self._contextual_chatter(), seconds=random.uniform(3.5, 5.0))
            interval = {
                "Calm": (150, 260),
                "Balanced": (90, 180),
                "Playful": (55, 115),
            }[self.personality.get()]
            self.next_chatter = now + timedelta(
                seconds=random.uniform(*interval)
            )

        if self.chatter_until and now >= self.chatter_until and not self._context_menu_active():
            self.chatter_until = None
            self.chatter_text = ""
            self._close_chatter_card()
        elif self.chatter_until and self.chatter_text:
            self._position_chatter_card()

        self._update_particles()

        if (now - self.last_fullscreen_check).total_seconds() >= 1.0:
            self.last_fullscreen_check = now
            self._update_fullscreen_visibility()

        # Legacy small offsets use a fixed 80 ms clock, independent of the
        # faster redraw rate. Doubling redraws must not double animation speed.
        self.frame = (time.monotonic() - self.animation_epoch) / .08
        if not self.was_hidden_for_fullscreen:
            self._draw()
        self.root.after(self._next_tick_delay(), self._tick)

    def _next_tick_delay(self) -> int:
        if self.was_hidden_for_fullscreen:
            return HIDDEN_TICK_MILLISECONDS
        if (
            self.dragging
            or self.active_alert_kind
            or self.prompt_visible
            or self.attention_stage > 0
            or self.motion_mode in (
                "walking",
                "following",
                "falling",
                "action",
                "escaping",
                "fetch_out",
                "fetch_pickup",
                "fetch_return",
                "fetch_offer",
            )
            or self.idle_mood
            or self.particles
            or self.state == "happy"
        ):
            return ACTIVE_TICK_MILLISECONDS
        return IDLE_TICK_MILLISECONDS

    def _contextual_chatter(self) -> str:
        hour = datetime.now().hour
        if 5 <= hour < 12:
            period = "morning"
        elif 12 <= hour < 18:
            period = "afternoon"
        elif 18 <= hour < 23:
            period = "evening"
        else:
            period = "late"
        key = self._current_theme()
        options = list(THEMES[key][4]) if key != "classic" else PET_CHATTER["panda"] + TIME_CHATTER[period]
        return random.choice(options)

    def _current_theme(self) -> str:
        if not hasattr(self, "theme_mode"):
            return "classic"
        return resolve_theme(datetime.now().date(), self.theme_mode.get(), self.birthday.get(),
                             [key for key,value in self.theme_enabled.items() if value.get()],
                             self.settings.get("festival_dates"), self.theme_hemisphere.get(),
                             self.thanksgiving_region.get())

    def _draw_theme_prop(self) -> None:
        key = self._current_theme()
        if key != "classic":
            body=next((item for item in self.canvas.find_all() if self.canvas.type(item)=="image"),None)
            if body:
                tags=self.canvas.gettags(body)
                self.canvas.itemconfigure(body,tags=(*tags,"season_body","outfit_"+key))

    def _play_theme_scene(self, key: str) -> None:
        if key not in getattr(self, "scene_manifest", {}):
            return
        if self.prompt_visible or self.active_alert_kind or self.dragging or self.state == "sad":
            return
        self._close_chatter_card()
        self._play_test_animation("theme:"+key, scene_duration(self.scene_manifest[key]))
        if hasattr(self,"desktop_effects") and self.theme_effects_enabled.get():
            self.desktop_effects.play(key,self._screen_bounds(),(self.pet_x+90,self.pet_y+105))

    def _play_theme_effect(self, key: str) -> None:
        if (key not in THEME_EFFECT_LABELS or not self.theme_effects_enabled.get()
                or self.prompt_visible or self.active_alert_kind or self.dragging or self.state == "sad"):
            return
        self._close_chatter_card()
        self._resize_anchored(SMALL_WIDTH, SMALL_HEIGHT)
        self._play_test_animation("pack:dance" if key == "holi" else "pack:victory", 7.0)
        self.desktop_effects.play(key, self._screen_bounds(), (self.pet_x+90, self.pet_y+105))

    def _refresh_theme_activities(self) -> None:
        section = getattr(self, "theme_activity_section", None)
        if section is None or not section.winfo_exists():
            return
        key = self._current_theme()
        effects = self.theme_effects_enabled.get()
        blocked = bool(self.prompt_visible or self.active_alert_kind or self.dragging or self.state == "sad")
        signature = (key, effects, blocked)
        if signature == getattr(self, "theme_activity_signature", None):
            return
        previous = getattr(self, "theme_activity_signature", None)
        self.theme_activity_signature = signature
        if previous is not None and previous[0] != key:
            self.home_pages[4].canvas.yview_moveto(0)
        for child in section.winfo_children():
            child.destroy()
        self.theme_activity_buttons = {}
        ttk.Label(section, text=THEMES[key][0] + " activities", style="CardTitle.TLabel").pack(anchor="w")
        options = theme_activity_options(key, self.scene_manifest, effects)
        for kind, label, enabled in options:
            callback = self._play_theme_scene if kind == "scene" else self._play_theme_effect
            button = ttk.Button(section, text=label,
                                command=lambda action=callback, theme=key: self._launch_home_activity(lambda: action(theme)))
            button.pack(fill="x", pady=(8, 0))
            button.configure(state="normal" if enabled and not blocked else "disabled")
            self.theme_activity_buttons[kind] = button
        message = ("Snooze or finish the current reminder before playing." if blocked else
                   "Choose a seasonal theme to see its activities here." if not options else
                   "Desktop effects are off. Enable them in Seasons & festivals." if key in THEME_EFFECT_LABELS and not effects else
                   "These activities match your active theme. Automatic timing is in Seasons & festivals.")
        ttk.Label(section, text=message, style="CardSub.TLabel").pack(anchor="w", pady=(8, 8))
        ttk.Button(section, text="Choose theme / timing", command=lambda: self.studio_notebook.select(6)).pack(anchor="w", pady=(0, 12))
        preview = getattr(self, "theme_preview_button", None)
        if preview is not None:
            preview.configure(state="normal" if options and not blocked else "disabled")
        for button in getattr(self, "activity_buttons", ()):
            button.configure(state="disabled" if blocked else "normal")

    def _draw_scene(self, key: str, elapsed: float) -> None:
        index = scene_pose(self.scene_manifest[key],elapsed)
        self.canvas.create_image(180 if key == "peekaboo" else SMALL_WIDTH//2,PET_CENTER_Y,
                                 image=(self._styled_image(f"scene_{key}_{index}") if key in ("log","meditate","peekaboo","spooky") else self.scene_images[key][index]), tags=("scene_body", "scene_"+key))

    def _check_theme_activity(self, now: datetime) -> None:
        if getattr(self, "night_active", False) or not hasattr(self, "theme_activity_enabled") or not self.theme_activity_enabled.get():
            return
        if now < self.next_theme_activity:
            return
        if (self.prompt_visible or self.active_alert_kind or self.dragging or self.state != "normal"
                or (self.motion_mode != "idle" and not (self.motion_mode == "walking" and not self.pending_edge_action and not self.manual_motion_until)) or self.idle_mood or self.chatter_until
                or self._studio_is_open()):
            return
        key = self._current_theme()
        self.next_theme_activity = now + timedelta(minutes=random.uniform(.85,1.15)*(self.theme_activity_minutes.get() if hasattr(self,"theme_activity_minutes") else 20))
        if key != "classic":
            self._play_theme_scene(key)
            self._show_chatter(THEMES[key][4][0], seconds=4)

    def _night_settings_changed(self) -> None:
        try:
            start = parse_water_clock(self.night_start.get())
            end = parse_water_clock(self.night_end.get())
            if start == end:
                raise ValueError("Sleep and wake times must be different.")
            self.night_start.set(start)
            self.night_end.set(end)
        except ValueError as error:
            self.night_feedback.set(str(error))
            return
        self.night_feedback.set("Night hours saved.")
        self._save_settings()

    def _update_night_behavior(self, now: datetime) -> None:
        if not hasattr(self, "night_enabled"):
            return
        try:
            scheduled = self.night_enabled.get() and clock_in_window(now, self.night_start.get(), self.night_end.get())
        except ValueError:
            scheduled = False
        manual = self.night_manual_until and now < self.night_manual_until
        if not scheduled or manual:
            if self.idle_mood in ("night_sleep", "night_check", "night_settle"):
                self.idle_mood = ""
                self.idle_mood_until = None
                self.next_idle_activity = now + timedelta(seconds=activity_delay(self.activity_minutes.get(), self.personality.get()))
            self.night_active = False
            self.night_phase = ""
            return
        self.night_active = True
        if (self.prompt_visible or self.active_alert_kind or self.dragging or self.state != "normal"
                or self._studio_is_open() or self.chatter_until):
            self.night_phase = ""
            return
        if self.idle_mood and self.idle_mood not in ("night_sleep", "night_check", "night_settle", "sleep", "yawn", "wave"):
            self.night_active = False
            self.night_phase = ""
            return
        if (self.motion_mode not in ("idle", "walking", "following") or getattr(self, "pending_edge_action", None)
                or (getattr(self, "manual_motion_until", None) and now < self.manual_motion_until)):
            self.night_active = False
            self.night_phase = ""
            return
        expected_mood = {"settle": "night_settle", "sleep": "night_sleep", "check": "night_check"}.get(self.night_phase)
        if expected_mood and self.idle_mood != expected_mood:
            self.night_phase = ""
        if not self.night_phase:
            if hasattr(self, "desktop_effects"):
                self.desktop_effects.stop()
            self._resize_anchored(SMALL_WIDTH, SMALL_HEIGHT)
            left, top, right, bottom = self._screen_bounds()
            corner = self.night_corner.get()
            target = left + 8 if corner == "Bottom left" or (corner == "Nearest" and self.pet_x < (left+right-SMALL_WIDTH)/2) else right-SMALL_WIDTH-8
            self.night_target_x = max(left, min(target, right-SMALL_WIDTH))
            self.night_target_y = max(top, bottom-SMALL_HEIGHT-8)
            self.pending_edge_action = None
            self.current_action = None
            self.idle_mood = ""
            self.idle_mood_until = None
            self.night_phase = "approach"
        if self.night_phase == "approach":
            distance = self.night_target_x-self.pet_x
            self.walk_direction = "right" if distance >= 0 else "left"
            # The corner is approached horizontally; never animate a walk through open air.
            step = min(abs(distance), (WALK_STRIDE_PIXELS*180/512)/(.5*self._walk_cycle_seconds())*(ACTIVE_TICK_MILLISECONDS/1000))
            self.pet_x += step if distance >= 0 else -step
            self.motion_mode = "walking"
            self._move_root(self.pet_x, self.pet_y)
            if abs(distance) <= step:
                self.pet_y = self.night_target_y
                self._move_root(self.pet_x, self.pet_y)
                self.motion_mode = "idle"
                self.night_phase = "settle"
                self.idle_mood = "night_settle"
                self.idle_mood_started_at = now
                self.idle_mood_until = now + timedelta(seconds=3)
            return
        if self.night_phase == "settle" and now >= self.idle_mood_until:
            self.night_phase = "sleep"
            self.idle_mood = "night_sleep"
            self.idle_mood_started_at = now
            self.night_next_check = now + timedelta(minutes=random.uniform(.85,1.15)*self.night_check_minutes.get())
        elif self.night_phase == "sleep" and now >= self.night_next_check:
            self.night_phase = "check"
            self.idle_mood = "night_check"
            self.idle_mood_started_at = now
            self.night_check_until = now + timedelta(seconds=4)
        elif self.night_phase == "check" and now >= self.night_check_until:
            self.night_phase = "sleep"
            self.idle_mood = "night_sleep"
            self.idle_mood_started_at = now
            self.night_next_check = now + timedelta(minutes=random.uniform(.85,1.15)*self.night_check_minutes.get())
        if self.night_phase in ("sleep", "check"):
            self.idle_mood_until = now + timedelta(seconds=2)

    def _update_inactivity_behavior(self, now: datetime) -> None:
        if (now - self.last_system_idle_check).total_seconds() >= 1.0:
            self.last_system_idle_check = now
            self.system_idle_seconds_cache = self._system_idle_seconds()
        idle_seconds = self.system_idle_seconds_cache
        if self._studio_is_open() or getattr(self, "night_active", False):
            return
        if self.idle_mood and self.idle_mood not in ("yawn", "sleep", "wave"):
            return
        if idle_seconds < 5:
            if self.user_was_inactive:
                self.user_was_inactive = False
                self.inactivity_yawn_shown = False
                if self.idle_mood in ("yawn", "sleep"):
                    self.idle_mood = "wave"
                    self.idle_mood_started_at = now
                    self.idle_mood_until = now + timedelta(seconds=2.5)
                    self.action_sequence_stage = -1
                    self._show_chatter("You’re back! I saved your spot.", seconds=3)
            return
        if (
            self.prompt_visible
            or self.dragging
            or self.state != "normal"
            or (self.motion_mode not in ("idle", "action") and not (self.motion_mode == "following" and getattr(self,"cursor_at_rest",False)))
        ):
            return
        if self.sleep_enabled.get() and idle_seconds >= self.sleep_after_minutes.get() * 60:
            self.user_was_inactive = True
            if self.idle_mood != "sleep":
                self.motion_mode = "idle"
                self.current_action = None
                self.idle_mood = "sleep"
                self.idle_mood_started_at = now
                self.action_sequence_stage = -1
            self.idle_mood_until = now + timedelta(seconds=2)
            return
        if idle_seconds >= self.yawn_after_seconds.get() and not self.inactivity_yawn_shown:
            self.user_was_inactive = True
            self.inactivity_yawn_shown = True
            self.motion_mode = "idle"
            self.current_action = None
            self.idle_mood = "yawn"
            self.idle_mood_started_at = now
            self.idle_mood_until = now + timedelta(seconds=5)
            self.action_sequence_stage = -1
            self._show_chatter("Big yawn… you’ve gone quiet.", seconds=4)

    def _behavior_settings_changed(self) -> None:
        self.cursor_session_kind="";self.cursor_session_until=None
        if self.motion_mode=="following":self.motion_mode="idle"
        self._save_settings()
        now = datetime.now()
        self.next_idle_activity = now + timedelta(seconds=activity_delay(self.activity_minutes.get(), self.personality.get()))
        self.idle_until = now + timedelta(seconds=self.roam_rest_seconds.get())
        self.next_hunger = now + timedelta(minutes=self.hunger_minutes.get())
        if not self.hunger_enabled.get():
            self.hungry = False
            self.hunger_requested = False

    def _update_hunger(self, now: datetime) -> None:
        if not self.hunger_enabled.get():
            return
        if now >= self.next_hunger:
            self.hungry = True
        if not self.hungry or self.hunger_requested or self._studio_is_open():
            return
        if self.prompt_visible or self.active_alert_kind or self.dragging or self.idle_mood or self.chatter_until or self.state != "normal" or self.motion_mode not in ("idle", "following"):
            return
        self.hunger_requested = True
        self._show_chatter("My tummy is rumbling! Click me for bamboo?", seconds=15)

    def feed_panda(self) -> None:
        if self.prompt_visible or self.active_alert_kind or self.dragging or self.state == "sad":
            return
        self.hungry = False
        self.hunger_requested = False
        self.next_hunger = datetime.now() + timedelta(minutes=self.hunger_minutes.get())
        self._play_test_animation("feed", 5.5)
        self._show_chatter("Crunch, crunch. Thank you for the bamboo!", seconds=5.5)

    def _update_idle_mood(self, now: datetime) -> None:
        if self.idle_mood and self.idle_mood_until and now >= self.idle_mood_until:
            self.idle_mood = ""
            self.idle_mood_until = None
            self.action_sequence_stage = -1
            self.idle_until = now + timedelta(seconds=self.roam_rest_seconds.get())
            if not self.chatter_until and not self.prompt_visible and not self.active_alert_kind:
                self._resize_anchored(SMALL_WIDTH,SMALL_HEIGHT)
        if getattr(self, "night_active", False):
            return
        if now < self.next_idle_activity or self._studio_is_open():
            return
        if (self.state != "normal" or self.prompt_visible or self.active_alert_kind or self.dragging
                or self.idle_mood or (self.motion_mode != "idle" and not (self.motion_mode=="following" and getattr(self,"cursor_at_rest",False)) and not (self.motion_mode == "walking" and not self.pending_edge_action and (not getattr(self,"manual_motion_until",None) or now >= self.manual_motion_until))) or self.chatter_until):
            return
        if self.auto_activity.get() == "Organic routine":
            if not hasattr(self, "organic_queue"):
                self.organic_queue = OrganicQueue()
            blocked = ("mirror", "boo") if not self.pranks_enabled.get() or now < self.next_prank else ()
            enabled = getattr(self, "routine_enabled", None)
            pool = routine_pool({key for key, value in enabled.items() if value.get()},
                                ROUTINE_ACTIVITIES, getattr(self, "hungry", False)) if enabled is not None else ROUTINE_ACTIVITIES
            key = self.organic_queue.choose(pool, blocked)
            if key:
                self.last_routine_key = key
                self._play_activity(key, automatic=True)
                self.next_idle_activity = now + timedelta(seconds=activity_delay(self.activity_minutes.get(), self.personality.get()))
            return
        self.next_idle_activity = now + timedelta(minutes=self.activity_minutes.get())
        if self.auto_activity.get() in ("Gentle routine", "Selected routine"):
            pool = list(GENTLE_ACTIVITIES) if self.auto_activity.get() == "Gentle routine" else [key for key,enabled in self.routine_enabled.items() if enabled.get()]
            pool=[key for key in pool if key not in ("mirror","boo") or (self.pranks_enabled.get() and now>=self.next_prank)]
            if pool:
                index = getattr(self,"routine_index",0) % len(pool)
                if len(pool)>1 and pool[index]==getattr(self,"last_routine_key",""):
                    index=(index+1)%len(pool)
                self.routine_index = index + 1
                self.last_routine_key=pool[index]
                self._play_activity(pool[index], automatic=True)
        elif self.auto_activity.get() == "Meditate":
            self._play_activity("meditate")
        else:
            for key,label in ACTIVITY_LABELS.items():
                if label==self.auto_activity.get() and key in ROUTINE_ACTIVITIES:
                    self._play_activity(key, automatic=True)
                    break


    def _check_cursor_reaction(self, now: datetime) -> None:
        if self._context_menu_active():
            return
        if getattr(self,"cursor_session_until",None) and now>=self.cursor_session_until:
            self.cursor_session_kind="";self.cursor_session_until=None
            if self.motion_mode=="following":self.motion_mode="idle"
        mode=getattr(self,"cursor_session_kind","") or (self.cursor_mode.get() if hasattr(self,"cursor_mode") else "Avoid" if self.cursor_games.get() else "Off")
        if not hasattr(self,"cursor_mode") and not getattr(self,"cursor_session_kind","") and not self.roam_enabled.get():
            return
        if getattr(self,"night_active",False) or getattr(self,"pending_edge_action",None) or mode=="Off" or self.active_alert_kind or self.prompt_visible or self.dragging or self.state!="normal" or self.idle_mood or getattr(self,"chatter_until",None) or self._studio_is_open():
            return
        if mode=="Follow":
            if self.motion_mode not in ("idle","walking","following"):
                return
            try:px,py=self.root.winfo_pointerxy()
            except tk.TclError:return
            cx = self.pet_x + SMALL_WIDTH/2
            dx = px-cx
            self.motion_mode = "following"
            left,top,right,bottom = self._screen_bounds()
            standoff = 0 if px <= left+SMALL_WIDTH/2 or px >= right-SMALL_WIDTH/2 else 140
            tx = max(left, min(px-(1 if dx >= 0 else -1)*standoff-SMALL_WIDTH/2, right-SMALL_WIDTH))
            remaining = abs(tx-self.pet_x)
            self.cursor_at_rest = abs(dx) <= standoff or remaining < 1
            if self.cursor_at_rest:
                return
            step = min(remaining, (WALK_STRIDE_PIXELS*180/512)/(0.5*self._walk_cycle_seconds())*(ACTIVE_TICK_MILLISECONDS/1000))
            self.walk_direction = "right" if tx >= self.pet_x else "left"
            self.pet_x += step if tx >= self.pet_x else -step
            self._move_root(self.pet_x, self.pet_y)
            return
        if (
            now < self.next_cursor_reaction
            or self.prompt_visible
            or self.dragging
            or self.state != "normal"
            or self.motion_mode not in ("idle", "walking")
            or self.idle_mood
        ):
            return
        try:
            pointer_x, pointer_y = self.root.winfo_pointerxy()
        except tk.TclError:
            self.next_cursor_reaction = now + timedelta(seconds=15)
            return
        distance = math.hypot(
            pointer_x - (self.pet_x + SMALL_WIDTH / 2),
            pointer_y - (self.pet_y + SMALL_HEIGHT / 2),
        )
        if distance <= 145:
            left, top, right, bottom = self._screen_bounds()
            self.target_x = escape_target(self.pet_x, pointer_x, left, right)
            self.target_y = self.pet_y
            self.walk_direction = "right" if self.target_x >= self.pet_x else "left"
            self.walk_speed = random.uniform(6.5, 8.5)
            self.motion_mode = "escaping"
            self.cursor_escape_until = now + timedelta(seconds=4)
            # Do not open chatter here: it pauses movement and used to stall the escape.
            self.next_cursor_reaction = now + timedelta(seconds=1)
        else:
            self.next_cursor_reaction = now + timedelta(seconds=1)

    def _check_scheduled_reminders(self, now: datetime) -> None:
        if self.active_alert_kind or (
            self.alert_window is not None and self.alert_window.winfo_exists()
        ):
            return
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            due = connection.execute(
                """
                SELECT reminder_id, title
                FROM personal_reminders
                WHERE status = 'scheduled' AND due_at <= ?
                ORDER BY due_at, reminder_id
                LIMIT 1
                """,
                (now.astimezone(timezone.utc).isoformat(timespec="seconds"),),
            ).fetchone()
        if due:
            if self.prompt_visible:
                self.prompt_visible = False
                self.water_prompt_deferred = True
            self._show_general_alert(
                title=str(due[1]),
                subtitle="Your reminder is due now",
                kind="personal",
                reminder_id=int(due[0]),
            )
            return
        if (
            not self.prompt_visible
            and self.movement_enabled.get()
            and now >= self.next_movement_reminder
        ):
            movement_title, movement_subtitle = random.choice(MOVEMENT_PROMPTS)
            self._show_general_alert(
                title=movement_title,
                subtitle=movement_subtitle,
                kind="movement",
            )

    def _show_general_alert(
        self, title: str, subtitle: str, kind: str,
        reminder_id: int | None = None,
    ) -> None:
        if self.active_alert_kind or self.prompt_visible:
            return
        if hasattr(self,"desktop_effects"):self.desktop_effects.stop()
        self._close_chatter_card()
        self.alert_previous_state = self.state
        self.active_alert_id = reminder_id
        self.active_alert_kind = kind
        self.alert_title = title
        self.alert_subtitle = subtitle
        self.motion_mode = "idle"
        self.current_action = None
        self.pending_edge_action = None
        self.idle_mood = ""
        self.state = "normal"
        self._resize_anchored(PROMPT_WIDTH, PROMPT_HEIGHT)
        self._begin_attention()
        self.root.deiconify()
        self.root.lift()
        self._play_reminder_sound()

    def _complete_active_alert(self) -> None:
        if self.active_alert_kind == "personal" and self.active_alert_id:
            with closing(sqlite3.connect(self.database_path)) as connection, connection:
                connection.execute(
                    "UPDATE personal_reminders SET status = 'done' WHERE reminder_id = ?",
                    (self.active_alert_id,),
                )
        elif self.active_alert_kind == "movement":
            self.next_movement_reminder = datetime.now() + timedelta(
                minutes=self.movement_minutes.get()
            )
        self._close_active_alert()
        self._show_chatter("All done! Panda high-five ✦", seconds=4)
        self._refresh_reminders()

    def _snooze_active_alert(self) -> None:
        snoozed_until = datetime.now(timezone.utc) + timedelta(minutes=10)
        if self.active_alert_kind == "personal" and self.active_alert_id:
            with closing(sqlite3.connect(self.database_path)) as connection, connection:
                connection.execute(
                    """
                    UPDATE personal_reminders
                    SET due_at = ?, status = 'scheduled'
                    WHERE reminder_id = ?
                    """,
                    (
                        snoozed_until.isoformat(timespec="seconds"),
                        self.active_alert_id,
                    ),
                )
        elif self.active_alert_kind == "movement":
            self.next_movement_reminder = datetime.now() + timedelta(minutes=10)
        preview = self.active_alert_kind.startswith("preview_")
        self._close_active_alert()
        self._show_chatter("Preview closed." if preview else "Okay, I’ll nudge you in 10!", seconds=4)
        self._refresh_reminders()

    def _close_active_alert(self) -> None:
        self.alert_window = None
        self.alert_pet_label = None
        self.alert_icon_label = None
        self.active_alert_id = None
        self.active_alert_kind = ""
        self.state = getattr(self,"alert_previous_state","normal")
        self._update_water_response(datetime.now())
        self._clear_attention()
        self._resize_anchored(SMALL_WIDTH, SMALL_HEIGHT)
        if getattr(self,"water_prompt_deferred",False):
            self.water_prompt_deferred = False
            self.show_prompt(automatic=not getattr(self, "water_prompt_manual", False))

    def _update_particles(self) -> None:
        alive: list[dict[str, float | str]] = []
        factor = ACTIVE_TICK_MILLISECONDS / 80
        for particle in self.particles:
            particle["x"] = float(particle["x"]) + float(particle["vx"]) * factor
            particle["y"] = float(particle["y"]) + float(particle["vy"]) * factor
            particle["life"] = float(particle["life"]) - factor
            particle["vy"] = float(particle["vy"]) + 0.025 * factor
            if float(particle["life"]) > 0:
                alive.append(particle)
        self.particles = alive

    def _update_fullscreen_visibility(self) -> None:
        should_hide = (
            not self.prompt_visible
            and not self.active_alert_kind
            and (self._studio_is_open() or (self.hide_fullscreen.get() and self._foreground_is_fullscreen()))
        )
        if should_hide and not self.was_hidden_for_fullscreen:
            self.root.withdraw()
            if self.chatter_window is not None and self.chatter_window.winfo_exists():
                self.chatter_window.withdraw()
            self.was_hidden_for_fullscreen = True
        elif not should_hide and self.was_hidden_for_fullscreen:
            self.root.deiconify()
            if self.chatter_until and self.chatter_text:
                self._show_chatter_card()
            self.was_hidden_for_fullscreen = False

    def _foreground_is_fullscreen(self) -> bool:
        if os.name != "nt":
            return False
        try:
            user32 = ctypes.windll.user32
            user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
            user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
            user32.GetForegroundWindow.restype = ctypes.c_void_p
            foreground = user32.GetForegroundWindow()
            if not foreground or foreground == self.root.winfo_id():
                return False

            class_name_buffer = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(foreground, class_name_buffer, 256)
            if class_name_buffer.value in {
                "Progman",
                "WorkerW",
                "Shell_TrayWnd",
                "Shell_SecondaryTrayWnd",
            }:
                return False

            process_id = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(
                foreground,
                ctypes.byref(process_id),
            )
            if process_id.value == os.getpid():
                return False

            class Rect(ctypes.Structure):
                _fields_ = [
                    ("left", ctypes.c_long),
                    ("top", ctypes.c_long),
                    ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long),
                ]

            rect = Rect()
            user32.GetWindowRect.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(Rect),
            ]
            user32.GetWindowThreadProcessId.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_ulong),
            ]
            if not user32.GetWindowRect(foreground, ctypes.byref(rect)):
                return False
            user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            user32.MonitorFromWindow.restype = ctypes.c_void_p
            monitor = user32.MonitorFromWindow(foreground, 2)

            class MonitorInfo(ctypes.Structure):
                _fields_ = [
                    ("cbSize", ctypes.c_ulong),
                    ("rcMonitor", Rect),
                    ("rcWork", Rect),
                    ("dwFlags", ctypes.c_ulong),
                ]

            info = MonitorInfo()
            info.cbSize = ctypes.sizeof(MonitorInfo)
            user32.GetMonitorInfoW.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(MonitorInfo),
            ]
            if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                return False
            monitor_rect = info.rcMonitor
            tolerance = 2
            return (
                rect.left <= monitor_rect.left + tolerance
                and rect.top <= monitor_rect.top + tolerance
                and rect.right >= monitor_rect.right - tolerance
                and rect.bottom >= monitor_rect.bottom - tolerance
            )
        except (AttributeError, OSError, ctypes.ArgumentError):
            return False

    def _update_roaming(self, now: datetime) -> None:
        if self.dragging or self.motion_mode == "following" or getattr(self, "night_active", False):
            return

        if self.motion_mode == "falling":
            self._update_falling(now)
            return

        if self.motion_mode == "fetch_pickup":
            if self.fetch_pause_until and now >= self.fetch_pause_until:
                if self.fetch_origin is None:
                    self.motion_mode = "idle"
                    return
                self.target_x, self.target_y = self.fetch_origin
                self.walk_direction = "right" if self.target_x >= self.pet_x else "left"
                self.walk_speed = 6.2
                self.motion_mode = "fetch_return"
            return

        if self.motion_mode == "fetch_offer":
            if self.fetch_pause_until and now >= self.fetch_pause_until:
                self.motion_mode = "idle"
                self.fetch_origin = None
                self.fetch_pause_until = None
                self.idle_until = now + timedelta(seconds=2)
            return

        if self.motion_mode == "action":
            if self.action_until and now >= self.action_until:
                self.motion_mode = "idle"
                self.current_action = None
                self.action_until = None
                self.idle_until = now + timedelta(
                    seconds=random.uniform(1.5, 4.0)
                )
            return

        if self.motion_mode == "idle":
            if now < self.idle_until:
                return
            self._choose_destination()
            return

        if self.motion_mode == "escaping" and self.cursor_escape_until and now >= self.cursor_escape_until:
            self.motion_mode = "idle"
            self.idle_until = now + timedelta(seconds=.4)
            return
        self.target_y = self.pet_y
        dx = self.target_x - self.pet_x
        dy = 0.0
        distance = math.hypot(dx, dy)
        if distance <= self.walk_speed:
            self.pet_x = self.target_x
            self.pet_y = self.target_y
            if self.motion_mode == "fetch_out":
                self.motion_mode = "fetch_pickup"
                self.fetch_pause_until = now + timedelta(seconds=1.5)
                self._show_chatter("Got it! Bringing it back!", seconds=2)
            elif self.motion_mode == "fetch_return":
                self.motion_mode = "fetch_offer"
                self.fetch_pause_until = now + timedelta(seconds=3)
                self._show_chatter("Again? Again? Again?", seconds=3)
            elif self.pending_edge_action:
                self.current_action = self.pending_edge_action
                self.pending_edge_action = None
                self.motion_mode = "action"
                self.action_started_at = now
                self.action_until = now + timedelta(
                    seconds=(28.0 if self.current_action == "bored_edge" else random.uniform(3.5, 5.5))
                )
            else:
                self.motion_mode = "idle"
                self.manual_motion_until = None
                self.idle_until = now + timedelta(seconds=self.roam_rest_seconds.get())
        else:
            step_speed = self.walk_speed * ACTIVE_TICK_MILLISECONDS / 80
            if self.motion_mode == "walking":
                step_speed = min(self.walk_speed, max(1.15, distance * 0.07))
            if self.motion_mode == "walking":
                # Match window travel to the supporting foot's backward motion.
                cycle_seconds=self._walk_cycle_seconds()
                step_speed=(WALK_STRIDE_PIXELS*180/512)/(0.5*cycle_seconds)*(ACTIVE_TICK_MILLISECONDS/1000)
                if self.pending_edge_action == "bored_edge":
                    step_speed=1.1 * ACTIVE_TICK_MILLISECONDS / 80
                step_speed=min(distance,step_speed)
            if self.motion_mode == "escaping":
                cycle = self.pack_manifest["run"]["frames"] * .14
                step_speed = min(distance, run_step(cycle, tick_seconds=ACTIVE_TICK_MILLISECONDS/1000))
            self.pet_x += (dx / distance) * step_speed
            self.pet_y += (dy / distance) * step_speed

        self._move_root(self.pet_x, self.pet_y)

    def _choose_edge_destination(self) -> None:
        left, top, right, bottom = self._screen_bounds()
        max_x = right - SMALL_WIDTH
        max_y = bottom - SMALL_HEIGHT
        side = random.choice(("left", "right"))
        self.target_x = float(left if side == "left" else max_x)
        self.target_y = self.pet_y
        self.walk_direction = "right" if self.target_x >= self.pet_x else "left"
        speed_ranges = {
            "Calm": (1.9, 2.8),
            "Balanced": (2.6, 4.1),
            "Playful": (3.5, 5.4),
        }
        self.walk_speed = random.uniform(*speed_ranges[self.personality.get()])
        self.motion_mode = "walking"

    def _choose_destination(self) -> None:
        # Regular roaming should actually visit the available edges, not only
        # random interior points whose chance of landing on an edge is tiny.
        if random.random() < 0.22:
            self._choose_edge_destination()
            return
        left, top, right, bottom = self._screen_bounds()
        max_x = right - SMALL_WIDTH
        max_y = bottom - SMALL_HEIGHT

        # Do not walk through empty space to a window ledge. Dragging or an
        # explicit future climbing action may change the horizontal lane.
        candidate_x = round(self.pet_x)
        candidate_y = self.pet_y
        for _ in range(10):
            candidate_x = random.randint(left, max_x)
            if abs(candidate_x - self.pet_x) >= 140:
                break

        self.target_x = float(candidate_x)
        self.target_y = float(candidate_y)
        self.walk_direction = (
            "right" if self.target_x >= self.pet_x else "left"
        )
        speed_ranges = {
            "Calm": (1.7, 2.7),
            "Balanced": (2.4, 4.0),
            "Playful": (3.2, 5.2),
        }
        self.walk_speed = random.uniform(*speed_ranges[self.personality.get()])
        self.motion_mode = "walking"
        if hasattr(self,"auto_activity") and self.auto_activity.get() == "Organic routine" and random.random() < {"Calm": .04, "Balanced": .12, "Playful": .25}[self.personality.get()]:
            self.motion_mode = "escaping"
            self.walk_speed = 7.5
            self.cursor_escape_until = datetime.now() + timedelta(seconds=random.uniform(3,7))

    def _update_falling(self, now: datetime) -> None:
        left, top, right, bottom = self._screen_bounds()
        factor = ACTIVE_TICK_MILLISECONDS / 80
        self.velocity_y += 0.72 * factor
        self.velocity_x *= 0.985 ** factor
        next_x = self.pet_x + self.velocity_x * factor
        next_y = self.pet_y + self.velocity_y * factor
        if next_y < top:
            next_y = float(top)
            self.velocity_y = abs(self.velocity_y) * 0.68

        if next_x <= left:
            next_x = float(left)
            self.velocity_x = abs(self.velocity_x) * 0.68
        elif next_x >= right - SMALL_WIDTH:
            next_x = float(right - SMALL_WIDTH)
            self.velocity_x = -abs(self.velocity_x) * 0.68

        landing_y = float(bottom - SMALL_HEIGHT)
        if self.velocity_y >= 0:
            center_x = next_x + SMALL_WIDTH / 2
            current_bottom = self.pet_y + SMALL_HEIGHT - 8
            next_bottom = next_y + SMALL_HEIGHT - 8
            for ledge_left, ledge_top, ledge_right in self._visible_window_ledges():
                if not (ledge_left + 8 <= center_x <= ledge_right - 8):
                    continue
                if current_bottom <= ledge_top <= next_bottom + 5:
                    landing_y = min(
                        landing_y,
                        float(ledge_top - SMALL_HEIGHT + 8),
                    )

        if next_y >= landing_y:
            self.pet_y = landing_y
            if self.velocity_y > 5.5:
                self.velocity_y = -min(3.2, self.velocity_y * 0.24)
                self.velocity_x *= 0.72
            else:
                self.velocity_x = 0.0
                self.velocity_y = 0.0
                self.motion_mode = "idle"
                self.idle_until = now + timedelta(seconds=random.uniform(2.0, 5.0))
                for _ in range(4):
                    self.particles.append(
                        {
                            "x": float(50 + random.randint(0, 18)),
                            "y": 103.0,
                            "vx": random.uniform(-0.6, 0.6),
                            "vy": random.uniform(-0.9, -0.4),
                            "life": float(random.randint(12, 22)),
                            "kind": "sparkle",
                        }
                    )
        else:
            self.pet_y = next_y
        self.pet_x = next_x
        self._move_root(self.pet_x, self.pet_y)

    def _visible_window_ledges(self) -> list[tuple[int, int, int]]:
        if os.name != "nt":
            return []
        now = datetime.now()
        if (now - self.window_ledge_cache_at).total_seconds() < 2.5:
            return self.window_ledge_cache
        ledges: list[tuple[int, int, int]] = []
        try:
            user32 = ctypes.windll.user32

            class Rect(ctypes.Structure):
                _fields_ = [
                    ("left", ctypes.c_long),
                    ("top", ctypes.c_long),
                    ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long),
                ]

            callback_type = ctypes.WINFUNCTYPE(
                ctypes.c_bool,
                ctypes.c_void_p,
                ctypes.c_void_p,
            )
            user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
            user32.IsIconic.argtypes = [ctypes.c_void_p]
            user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
            user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
            user32.GetWindowRect.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(Rect),
            ]
            user32.EnumWindows.argtypes = [callback_type, ctypes.c_void_p]
            own_window = self.root.winfo_id()
            left, top, right, bottom = self._screen_bounds()

            def collect(hwnd: int, _lparam: int) -> bool:
                if hwnd == own_window:
                    return True
                process_id = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
                if process_id.value == os.getpid():
                    return True
                if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                    return True
                if user32.GetWindowTextLengthW(hwnd) <= 0:
                    return True
                rect = Rect()
                if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    return True
                width = rect.right - rect.left
                height = rect.bottom - rect.top
                if width < 220 or height < 120:
                    return True
                if rect.top <= top + 45 or rect.top >= bottom - 70:
                    return True
                if rect.right <= left or rect.left >= right:
                    return True
                ledges.append((int(rect.left), int(rect.top), int(rect.right)))
                return True

            callback = callback_type(collect)
            user32.EnumWindows(callback, 0)
        except (AttributeError, OSError, ctypes.ArgumentError):
            return []
        self.window_ledge_cache = ledges
        self.window_ledge_cache_at = now
        return ledges

    def _draw(self) -> None:
        self._draw_pet_scene()
        self._draw_theme_prop()
        if self.height > SMALL_HEIGHT and not self.prompt_visible and not self.active_alert_kind:
            self.canvas.move("all", 0, 140)
        if self.chatter_until and self.chatter_text and not self.prompt_visible and not self.active_alert_kind:
            self._render_chatter_card()
        offset_x, offset_y = getattr(self, "pet_canvas_offset", (0, 140 if self.height > SMALL_HEIGHT else 0))
        for item in self.canvas.find_all():
            if "cloud" not in self.canvas.gettags(item):
                self.canvas.move(item, offset_x, offset_y - (140 if self.height > SMALL_HEIGHT else 0))
        theme = self._current_theme()
        if theme != "classic":
            self.canvas.itemconfigure("cloud_tail", fill=THEMES[theme][1], outline=THEMES[theme][1])
        if getattr(self, "cloud_left", False):
            self.canvas.scale("cloud", 180, 0, -1, 1)
            # Mirror the outline/tail, but preserve reading and button order.
            self.canvas.scale("cloud_content", 88, 0, -1, 1)
            self.canvas.move("cloud", offset_x - 180, 0)
        else:
            self.canvas.move("cloud", offset_x, 0)
        if getattr(self, "cloud_below", False):
            self.canvas.move("cloud", 0, 164 + offset_y)
            for item, y in zip(self.canvas.find_withtag("cloud_tail"), (130, 149)):
                coords = self.canvas.coords(item)
                self.canvas.coords(item, coords[0], y + offset_y, coords[2], y + offset_y + 10)
        else:
            self.canvas.move("cloud", 0, offset_y - (140 if self.height > SMALL_HEIGHT else 0))

    def _walk_cycle_seconds(self) -> float:
        personality = self.personality.get() if hasattr(self,"personality") else "Balanced"
        factor = {"Calm":0.82, "Balanced":1.0, "Playful":1.16}.get(personality,1.0)
        return 8*self.walk_frame_ms.get()/1000/factor

    def _locomotion_frame(self, kind: str) -> int:
        now = time.monotonic()
        signature = (kind,self.walk_direction,self.motion_mode)
        if getattr(self,"gait_signature",None) != signature:
            self.gait_signature = signature
            self.gait_started = now
        milliseconds = self.walk_frame_ms.get() if kind == "walk" else 140
        count = len(WALK_FRAME_ORDER) if kind == "walk" else self.pack_manifest[kind]["frames"]
        interval = self._walk_cycle_seconds()/count if kind == "walk" else milliseconds/1000
        return 1 + int((now-self.gait_started)/interval) % count

    def _locomotion_paused(self) -> bool:
        # Chatter suspends both roaming and cursor games in _tick. Rendering
        # must obey that same pause, including hover's water-total cloud.
        return bool(self._context_menu_active() or getattr(self, "chatter_until", None) or self._studio_is_open()
                    or (self.motion_mode == "following"
                        and getattr(self, "cursor_at_rest", False)))

    def _draw_pet_scene(self) -> None:
        self.canvas.delete("all")
        if self.motion_mode not in ("walking","following","escaping"):
            self.gait_signature=None
        if self.active_alert_kind:
            self._draw_cloud_alert()
            return
        if self.prompt_visible:
            self._draw_prompt()
            return

        if self.dragging:
            sway = int(math.sin(self.frame * 0.55) * 3)
            self.canvas.create_image(
                SMALL_WIDTH // 2 + sway,
                PET_CENTER_Y,
                image=self._image("asking"),
            )
            self._draw_overlays()
            return

        if (self.state == "normal" and not self.idle_mood
                and self.motion_mode in ("walking", "following", "escaping")
                and self._locomotion_paused()):
            self.gait_signature = None
            self.canvas.create_image(SMALL_WIDTH // 2, PET_CENTER_Y,
                                     image=self._image("normal"))
            self._draw_overlays()
            return

        if self.motion_mode == "falling":
            wobble = int(math.sin(self.frame * 0.8) * 5)
            image_key = "happy" if self.velocity_y < 1 else "asking"
            self.canvas.create_image(
                SMALL_WIDTH // 2 + wobble,
                PET_CENTER_Y,
                image=self._image(image_key),
            )
            self._draw_overlays()
            return

        if self.idle_mood:
            self._draw_ground_shadow()
            self._draw_idle_mood()
            self._draw_overlays()
            return

        if (
            self.state == "normal"
            and self.motion_mode in ("escaping", "fetch_out", "fetch_return")
        ):
            self._draw_ground_shadow()
            if self.motion_mode == "fetch_out":
                image_key = "fetch_chase"
            elif self.motion_mode == "fetch_return":
                image_key = "fetch_carry"
            else:
                run_frame = self._locomotion_frame("run")
                image_key = f"run_{self.walk_direction}_{run_frame}"
            self.canvas.create_image(
                SMALL_WIDTH // 2,
                PET_CENTER_Y,
                image=self._image(image_key),
            )
            self._draw_overlays()
            return

        if self.state == "normal" and self.motion_mode == "fetch_pickup":
            self._draw_ground_shadow()
            self.canvas.create_image(SMALL_WIDTH // 2, PET_CENTER_Y, image=self._image("fetch_look"))
            self._draw_overlays()
            return

        if self.state == "normal" and self.motion_mode == "fetch_offer":
            self._draw_ground_shadow()
            self.canvas.create_image(SMALL_WIDTH // 2, PET_CENTER_Y, image=self._image("fetch_offer"))
            self._draw_overlays()
            return

        if (
            self.state == "normal"
            and self.motion_mode in ("walking","following")
        ):
            self._draw_ground_shadow()
            if self.motion_mode=="following" and getattr(self,"cursor_at_rest",False):
                self.canvas.create_image(SMALL_WIDTH//2,PET_CENTER_Y,image=self._image("normal"))
                self._draw_overlays()
                return
            # One phase drives the actual stride. The sheet already contains
            # body movement, so do not layer a second bounce over it.
            if self.pending_edge_action == "bored_edge":
                index=(3,4,5,4)[int((time.monotonic()-self.bored_walk_started)/0.7)%4]
                variant="bored_shuffle_left" if self.walk_direction=="left" else "bored_shuffle"
                self.canvas.create_image(SMALL_WIDTH//2,PET_CENTER_Y,image=self._styled_image(f"pack_{variant}_{index}"))
                self._draw_overlays()
                return
            walk_frame = self._locomotion_frame("walk")
            image_key = f"walk_{self.walk_direction}_{walk_frame}"
            self.canvas.create_image(
                SMALL_WIDTH // 2,
                PET_CENTER_Y,
                image=self._image(image_key),
            )
            self._draw_overlays()
            return

        if (
            self.state == "normal"
            and self.motion_mode == "action"
            and self.current_action
        ):
            if self.current_action.startswith("pack:"):
                self._draw_pack_animation(self.current_action[5:], (datetime.now()-self.action_started_at).total_seconds())
                self._draw_overlays()
                return
            self._draw_ground_shadow()
            phase = self.frame * 0.45
            offset_x = 0
            offset_y = int(math.sin(phase) * 2)
            elapsed = (datetime.now() - self.action_started_at).total_seconds()
            remaining = (
                (self.action_until - datetime.now()).total_seconds()
                if self.action_until
                else 1.0
            )
            if self.current_action == "bored_edge":
                self._draw_bored_sequence(elapsed)
                self._draw_overlays()
                return
            if self.current_action in FREE_IDLE_MOODS:
                duration = max(0.1, elapsed + max(0.0, remaining))
                progress = min(1.0, elapsed / duration)
                action_image = self._natural_pose(self.current_action, progress)
                if self.current_action == "somersault" and 0.24 <= progress <= 0.72:
                    airborne = (progress - 0.24) / 0.48
                    offset_x = int(-8 + (airborne * 16))
                    offset_y = -int(math.sin(airborne * math.pi) * 14)
                elif self.current_action == "sneeze" and action_image == "sneeze":
                    offset_x = int(math.sin(phase * 4.2) * 3)
                elif self.current_action in ("stretch", "bow"):
                    offset_y = -int(abs(math.sin(phase * 1.6)) * 3)
                elif self.current_action in ("meditate", "sploot"):
                    offset_y = int(abs(math.sin(phase * 0.7)) * 2)
            else:
                action_image = self.current_action
                if elapsed < 0.28 or remaining < 0.32:
                    action_image = "normal"
                    offset_y = 2 if elapsed < 0.28 else 0
            if action_image == self.current_action and self.current_action == "action_hang":
                offset_x = int(math.sin(phase) * 4)
                offset_y = int(abs(math.sin(phase)) * 2)
            elif action_image == self.current_action and self.current_action == "action_bamboo":
                offset_y = int(math.sin(phase * 0.6) * 1)
            elif self.current_action == "staff" and action_image == self.current_action:
                if elapsed < 0.75:
                    action_image = "kungfu"
                offset_x = int(math.sin(phase * 1.8) * 3)
                offset_y = -int(abs(math.sin(phase * 1.3)) * 3)
            self.canvas.create_image(
                (SMALL_WIDTH // 2) + offset_x,
                PET_CENTER_Y + offset_y,
                image=self._image(action_image),
            )
            self._draw_overlays()
            return

        bounce = 0
        if self.state == "happy":
            bounce = int(abs(math.sin(self.frame * 0.65)) * 10)
        elif self.state == "normal":
            bounce = int(abs(math.sin(self.frame * 0.12)) * 1)

        self._draw_ground_shadow()
        idle_image = self.state
        if self.state == "normal" and self.frame % 95 < 5:
            idle_image = "blink"
        self.canvas.create_image(
            SMALL_WIDTH // 2,
            PET_CENTER_Y - bounce,
            image=self._image(idle_image),
        )

        self._draw_overlays()

    def _draw_ground_shadow(self) -> None:
        # A painted ground line obscured the curved feet. Keep the full silhouette.
        return

    def _draw_mirror_routine(self, elapsed):
        index=mirror_pose(elapsed)
        theme=self._current_theme()
        cache=(theme,index)
        if cache not in self.playful_photos:
            raw=self.image_pil[f"pack_mirror_{index}"]
            dressed=self.wardrobe.dress(raw,theme,f"pack_mirror_{index}")
            self.playful_photos[cache]=ImageTk.PhotoImage(compose_mirror(dressed,self.mirror_prop))
            while len(self.playful_photos)>32:self.playful_photos.popitem(last=False)
        self.canvas.create_image(180,PET_CENTER_Y,image=self.playful_photos[cache],tags=("scene_body","mirror_body"))

    def _draw_boo_routine(self, elapsed):
        stage,key,caption=boo_phase(elapsed)
        if stage!=self.prank_caption_stage:
            self.prank_caption_stage=stage
            self._show_chatter(caption,seconds=max(.2,BOO_DURATION-elapsed))
        self.canvas.create_image(90,PET_CENTER_Y,image=self._styled_image(key),tags=("boo_body",))

    def _draw_idle_mood(self) -> None:
        elapsed = (datetime.now()-self.idle_mood_started_at).total_seconds()
        if self.idle_mood.startswith("story:"):
            pose, local_time = story_pose(self.idle_mood[6:], elapsed)
            if self.idle_mood == "story:shadow_game":
                self.canvas.create_oval(30,164,160,178,fill="#8c8991",outline="")
            self._draw_pack_animation(pose, local_time)
            return
        if self.idle_mood in ("night_sleep", "night_check", "night_settle"):
            if self.idle_mood == "night_check":
                # Hold the lying, half-open-eye pose, without progressing to
                # the sitting/fully awake frames of the daytime wake sequence.
                self._draw_pack_animation("wake_up", min(elapsed, .45))
            elif self.idle_mood == "night_settle":
                self._draw_pack_animation("yawn_stretch", elapsed)
            else:
                self._draw_pack_animation("sleep", elapsed)
            return
        if self.idle_mood=="mirror_surprise":
            self._draw_mirror_routine(elapsed)
            return
        if self.idle_mood=="boo_prank":
            self._draw_boo_routine(elapsed)
            return
        if self.idle_mood.startswith("theme:"):
            self._draw_scene(self.idle_mood.split(":",1)[1], elapsed)
            return
        if self.idle_mood == "peekaboo_pillar":
            self._draw_scene("peekaboo",elapsed)
            return
        if self.idle_mood == "log_play":
            self._draw_scene("log", elapsed)
            return
        if self.idle_mood in ("wind_down", "groom"):
            sequence = WIND_DOWN_SEQUENCE if self.idle_mood == "wind_down" else GROOM_SEQUENCE
            key, elapsed = sequence_pose(sequence,(datetime.now()-self.idle_mood_started_at).total_seconds())
            self._draw_pack_animation(key, elapsed)
            return
        if self.idle_mood == "meditate":
            self._draw_scene("meditate", elapsed)
            return
        if self.idle_mood=="bored":
            self._draw_bored_sequence((datetime.now()-self.idle_mood_started_at).total_seconds())
            return
        pack_aliases={"wave":"wave","nuzzle":"petting","yawn":"yawn_stretch","sleep":"sleep",
                      "dance":"dance","kungfu_combo":"kung_fu","somersault":"forward_roll","sneeze":"sneeze",
                      "stretch":"lazy_stretch","bow":"bow","sploot":"sploot","bored":"bored_shuffle",
                      "ear_rub":"ear_rub","jump":"jump","feed":"eat_bamboo"}
        key=self.idle_mood.removeprefix("pack:") if self.idle_mood.startswith("pack:") else pack_aliases.get(self.idle_mood)
        if key in self.pack_manifest:
            self._draw_pack_animation(key,(datetime.now()-self.idle_mood_started_at).total_seconds())
            return
        phase = self.frame * 0.32
        mood = self.idle_mood
        elapsed = max(0.0, (datetime.now() - self.idle_mood_started_at).total_seconds())
        if mood == "wave":
            progress = min(1.0, elapsed / 2.5)
            image_key = self._natural_pose("wave", progress)
            sway = int(math.sin(progress * math.tau * 3) * 2)
            self.canvas.create_image(
                SMALL_WIDTH // 2 + sway,
                PET_CENTER_Y + int(math.sin(phase) * 2),
                image=self._image(image_key),
            )
        elif mood == "nuzzle":
            duration = max(0.1, elapsed + max(
                0.0,
                (self.idle_mood_until - datetime.now()).total_seconds()
                if self.idle_mood_until
                else 0.0,
            ))
            image_key = self._natural_pose("nuzzle", min(1.0, elapsed / duration))
            self.canvas.create_image(
                SMALL_WIDTH // 2,
                PET_CENTER_Y + int(math.sin(phase) * 2),
                image=self._image(image_key),
            )
        elif mood == "yawn":
            if elapsed < 0.7:
                yawn_key = "normal"
            elif elapsed < 1.7:
                yawn_key = "yawn_1"
            elif elapsed < 3.6:
                yawn_key = "yawn_2"
            elif elapsed < 4.5:
                yawn_key = "stretch"
            else:
                yawn_key = "normal"
            self.canvas.create_image(
                SMALL_WIDTH // 2,
                PET_CENTER_Y + int(abs(math.sin(phase)) * 2),
                image=self._image(yawn_key),
            )
        elif mood in ("sleep", "nap"):
            self._draw_sleep_animation(elapsed)
        elif mood == "dance":
            duration = max(0.1, elapsed + max(
                0.0,
                (self.idle_mood_until - datetime.now()).total_seconds()
                if self.idle_mood_until
                else 0.0,
            ))
            progress = min(1.0, elapsed / duration)
            offset_x = int(math.sin(phase * 1.8) * 5)
            bounce = int(abs(math.sin(phase * 2.2)) * 8)
            self.canvas.create_image(
                SMALL_WIDTH // 2 + offset_x,
                PET_CENTER_Y - bounce,
                image=self._image(self._natural_pose("dance", progress)),
            )
            self.canvas.create_text(
                91,
                43,
                text="♪",
                fill=PALETTE["purple"],
                font=("Segoe UI Symbol", 13, "bold"),
            )
        elif mood == "kungfu_combo":
            self._draw_kungfu_combo(elapsed)
        elif mood == "feed":
            index = min(3, int(elapsed / 0.4)) if elapsed < 1.6 else 2 + (int(elapsed / 0.5) % 2)
            self.canvas.create_image(SMALL_WIDTH // 2, PET_CENTER_Y, image=self._image(f"feed_{index}"))
        elif mood in FREE_IDLE_MOODS:
            duration = max(0.1, elapsed + max(
                0.0,
                (self.idle_mood_until - datetime.now()).total_seconds()
                if self.idle_mood_until
                else 0.0,
            ))
            progress = min(1.0, elapsed / duration)
            offset_x = 0
            offset_y = 0
            if mood == "somersault":
                offset_x = int(math.sin(phase * 1.8) * 7)
                offset_y = -int(abs(math.sin(phase * 1.8)) * 8)
            elif mood == "sneeze":
                offset_x = int(math.sin(phase * 4.2) * 3)
            elif mood in ("stretch", "bow"):
                offset_y = -int(abs(math.sin(phase * 1.6)) * 4)
            elif mood in ("meditate", "sploot", "bored"):
                offset_y = int(abs(math.sin(phase * 0.7)) * 2)
            remaining = (
                (self.idle_mood_until - datetime.now()).total_seconds()
                if self.idle_mood_until
                else 1.0
            )
            action_image = self._natural_pose(mood, progress)
            if elapsed < 0.18 or remaining < 0.20:
                offset_x = 0
                offset_y = 2 if elapsed < 0.18 else 0
            self.canvas.create_image(
                SMALL_WIDTH // 2 + offset_x,
                PET_CENTER_Y + offset_y,
                image=self._image(action_image),
            )
            if mood == "sneeze" and action_image == mood:
                self.canvas.create_text(
                    94,
                    35,
                    text="achoo!",
                    fill=GLASS["aqua"],
                    font=("Segoe UI Variable Text", 7, "bold"),
                )
        else:
            float_y = int(math.sin(phase) * 2)
            self.canvas.create_image(
                SMALL_WIDTH // 2,
                PET_CENTER_Y + float_y,
                image=self._image("normal"),
            )
            for x, y, size in ((87, 34, 5), (94, 25, 8), (104, 16, 11)):
                self.canvas.create_oval(
                    x - size,
                    y - size,
                    x + size,
                    y + size,
                    fill=PALETTE["sky"],
                    outline="#91BBD5",
                )

    @staticmethod
    def _natural_pose(action: str, progress: float) -> str:
        if action == "somersault":
            if progress < 0.18 or progress > 0.88:
                return "normal"
            return f"packframe:forward_roll:{min(7, int((progress - 0.18) / 0.70 * 8))}"
        progress = max(0.0, min(1.0, progress))
        sequences = {
            "wave": (
                (0.00, "normal"),
                (0.10, "asking"),
                (0.22, "wave"),
                (0.38, "asking"),
                (0.50, "wave"),
                (0.66, "asking"),
                (0.78, "wave"),
                (0.92, "normal"),
            ),
            "jump": (
                (0.00, "normal"),
                (0.12, "bow"),
                (0.24, "stretch"),
                (0.36, "happy"),
                (0.52, "kungfu"),
                (0.66, "happy"),
                (0.80, "stretch"),
                (0.92, "normal"),
            ),
            "stretch": (
                (0.00, "normal"),
                (0.14, "bow"),
                (0.28, "stretch"),
                (0.78, "bow"),
                (0.92, "normal"),
            ),
            "sneeze": (
                (0.00, "normal"),
                (0.16, "asking"),
                (0.32, "yawn_1"),
                (0.50, "sneeze"),
                (0.72, "asking"),
                (0.90, "normal"),
            ),
            "meditate": (
                (0.00, "normal"),
                (0.12, "bow"),
                (0.24, "meditate"),
                (0.80, "blink"),
                (0.88, "meditate"),
                (0.94, "normal"),
            ),
            "sploot": (
                (0.00, "normal"),
                (0.12, "bow"),
                (0.24, "stretch"),
                (0.36, "sploot"),
                (0.80, "stretch"),
                (0.92, "normal"),
            ),
            "bow": (
                (0.00, "normal"),
                (0.18, "bow"),
                (0.78, "bow"),
                (0.90, "normal"),
            ),
            "somersault": (
                (0.00, "normal"),
                (0.10, "stretch"),
                (0.24, "kungfu"),
                (0.36, "somersault"),
                (0.72, "bow"),
                (0.88, "normal"),
            ),
            "nuzzle": (
                (0.00, "normal"),
                (0.16, "asking"),
                (0.30, "nuzzle"),
                (0.72, "happy"),
                (0.88, "normal"),
            ),
            "dance": (
                (0.00, "normal"),
                (0.10, "stretch"),
                (0.22, "happy"),
                (0.38, "wave"),
                (0.54, "happy"),
                (0.70, "wave"),
                (0.86, "happy"),
                (0.94, "normal"),
            ),
        }
        sequence = sequences.get(action)
        if not sequence:
            return action
        pose = sequence[0][1]
        for threshold, candidate in sequence:
            if progress < threshold:
                break
            pose = candidate
        return pose

    def _draw_sleep_animation(self, elapsed: float) -> None:
        breath_phase = elapsed * 2.0
        breathe = int((math.sin(breath_phase) + 1.0) * 1.5)
        self.canvas.create_image(
            SMALL_WIDTH // 2,
            PET_CENTER_Y + breathe,
            image=self._image("sleep"),
        )
        z_colours = ("#B9AFE0", "#9181CA", "#6F5BAE")
        for index in range(3):
            progress = ((elapsed * 0.32) + (index * 0.31)) % 1.0
            x = 79 + (index * 8) + int(math.sin((progress * math.tau) + index) * 2)
            y = 54 - int(progress * 38)
            self.canvas.create_text(
                x,
                y,
                text="z",
                fill=z_colours[index],
                font=("Segoe UI Variable Display", 7 + (index * 2), "bold"),
            )

    def _draw_kungfu_combo(self, elapsed: float) -> None:
        self._draw_pack_animation("kung_fu",elapsed)
        return
        if elapsed < 0.45:
            stage, image_key, offset_x, offset_y = 0, "normal", 0, 3
        elif elapsed < 1.00:
            stage, image_key, offset_x, offset_y = 1, "stretch", 0, -2
        elif elapsed < 1.80:
            stage, image_key = 2, "kungfu"
            offset_x = int(math.sin(elapsed * 18) * 3)
            offset_y = -int(abs(math.sin(elapsed * 8)) * 5)
        elif elapsed < 2.75:
            stage, image_key = 3, "somersault"
            turn = (elapsed - 1.80) / 0.95
            offset_x = int(-12 + (turn * 24))
            offset_y = -int(math.sin(turn * math.pi) * 16)
        elif elapsed < 3.55:
            stage, image_key = 4, "kungfu"
            offset_x = int(math.sin(elapsed * 20) * 4)
            offset_y = -int(abs(math.sin(elapsed * 9)) * 4)
        elif elapsed < 4.35:
            stage, image_key = 5, "stretch"
            offset_x = 0
            offset_y = int(abs(math.sin((elapsed - 3.55) * math.pi * 2)) * 4)
        else:
            stage, image_key, offset_x, offset_y = 6, "bow", 0, 1

        if stage != self.action_sequence_stage:
            self.action_sequence_stage = stage
            if stage in (2, 4, 5):
                for _index in range(5):
                    self.particles.append(
                        {
                            "x": float(58 + random.randint(-16, 16)),
                            "y": float(75 + random.randint(-8, 8)),
                            "vx": random.uniform(-0.8, 0.8),
                            "vy": random.uniform(-1.4, -0.5),
                            "life": float(random.randint(12, 22)),
                            "kind": "sparkle",
                        }
                    )
                self.particles = self.particles[-28:]

        self.canvas.create_image(
            (SMALL_WIDTH // 2) + offset_x,
            PET_CENTER_Y + offset_y,
            image=self._image(image_key),
        )
        if stage in (2, 4):
            self.canvas.create_text(
                96,
                32,
                text="hiya!",
                fill="#6F5BAE",
                font=("Segoe UI Variable Display", 7, "bold"),
            )

    def _draw_bored_sequence(self, elapsed: float) -> None:
        key="sit_on_log" if elapsed < 14 else "balance_on_log"
        self._draw_pack_animation(key, elapsed if elapsed < 14 else elapsed-14)
        return
        frame_times = (0.0, 3.0, 6.0, 9.0, 12.0, 16.0, 20.0, 24.0)
        frame_number = 1
        for index, start_time in enumerate(frame_times, start=1):
            if elapsed >= start_time:
                frame_number = index
        sway = int(math.sin(elapsed * 2.1) * 1)
        self.canvas.create_image(
            SMALL_WIDTH // 2 + sway,
            PET_CENTER_Y,
            image=self._image(f"bored_{frame_number}"),
        )
        if frame_number == 6:
            progress = min(1.0, max(0.0, elapsed - frame_times[5]))
            self.canvas.create_text(
                145 + int(progress * 12),
                72 - int(progress * 16),
                text="· sigh ·",
                fill="#BDB4E2",
                font=("Segoe UI Variable Display", 8, "italic"),
            )

    def _draw_overlays(self) -> None:
        for particle in self.particles:
            x = float(particle["x"])
            y = float(particle["y"])
            if particle["kind"] == "heart":
                self.canvas.create_text(
                    x,
                    y,
                    text="♥",
                    fill="#F08BAA",
                    font=("Segoe UI Symbol", 9, "bold"),
                )
            elif particle["kind"] == "sparkle":
                self.canvas.create_text(
                    x,
                    y,
                    text="✦",
                    fill="#E5B84C",
                    font=("Segoe UI Symbol", 8, "bold"),
                )
            elif particle["kind"] == "droplet":
                self.canvas.create_text(
                    x,
                    y,
                    text="●",
                    fill="#64BEE7",
                    font=("Segoe UI Symbol", 7, "bold"),
                )
            else:
                self.canvas.create_text(
                    x,
                    y,
                    text="❧",
                    fill="#63B79A",
                    font=("Segoe UI Symbol", 9, "bold"),
                )

    def _today_total(self) -> int:
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            return int(
                connection.execute(
                    """
                    SELECT COALESCE(SUM(millilitres), 0)
                    FROM water_entries
                    WHERE substr(recorded_at, 1, 10) = ?
                    """,
                    (datetime.now().date().isoformat(),),
                ).fetchone()[0]
            )

    def _cloud_shape(self, canvas, x1, y1, x2, y2, fill, outline) -> None:
        key = self._current_theme()
        if key != "classic":
            fill, outline = THEMES[key][1:3]
        # Broad rounded lobes, with all padding inside the declared bounds.
        contour = [(0.04,0.45),(0.02,0.28),(0.13,0.20),(0.16,0.07),(0.32,0.09),
                   (0.42,0.01),(0.59,0.06),(0.73,0.04),(0.84,0.18),(0.96,0.20),
                   (0.98,0.39),(0.95,0.57),(0.98,0.76),(0.88,0.86),(0.78,0.96),
                   (0.61,0.93),(0.49,0.99),(0.32,0.94),(0.18,0.96),(0.10,0.82),
                   (0.02,0.75),(0.04,0.59)]
        points = [v for x,y in contour for v in (x1+x*(x2-x1),y1+y*(y2-y1))]
        canvas.create_polygon(points, smooth=True, splinesteps=24, fill=fill, outline=outline, width=1, tags="cloud")

    def _draw_cloud_alert(self) -> None:
        self._cloud_shape(self.canvas, 194, 6, 350, 164, PALETTE["cream"], "#E0D4ED")
        self.canvas.create_oval(179, 166, 191, 178, fill=PALETTE["cream"], outline="#E0D4ED", tags=("cloud", "cloud_tail"))
        self.canvas.create_oval(167, 185, 175, 193, fill=PALETTE["cream"], outline="#E0D4ED", tags=("cloud", "cloud_tail"))
        personal = "personal" in self.active_alert_kind
        elapsed = (datetime.now() - self.attention_started_at).total_seconds() if self.attention_started_at else 0
        pose = f"clock_{min(5, int(elapsed / 0.22))}" if personal else f"hoop_{int(elapsed / 0.22) % 8}"
        self.canvas.create_image(90, 234, image=self._image(pose))
        if personal:
            title_font = tkfont.Font(family="Segoe UI",size=-15,weight="bold")
            title = fit_cloud_text(self.alert_title,title_font.measure,126,3)
        else:
            title = "Time to move!"
        self.canvas.create_text(272, 25, tags=("cloud", "cloud_content"), text=title, anchor="n", width=126,
                                fill=PALETTE["ink"], font=("Segoe UI", -15, "bold"), justify="center")
        self.canvas.create_text(272, 97, tags=("cloud", "cloud_content"), text=self.alert_subtitle if personal else "Hula, stretch, or take a little walk.",
                                width=126, fill=PALETTE["muted"], font=("Segoe UI", -13), justify="center")
        self._answer_button(204, 126, 257, 150, "Done", PALETTE["purple"], PALETTE["purple_dark"], "alert_done")
        self._answer_button(263, 126, 340, 150, "10 min", PALETTE["teal"], "#439D87", "alert_snooze")
        self.canvas.tag_bind("alert_done", "<Button-1>", lambda event: self._complete_active_alert())
        self.canvas.tag_bind("alert_snooze", "<Button-1>", lambda event: self._snooze_active_alert())

    def _draw_prompt(self) -> None:
        self._cloud_shape(self.canvas, 194, 6, 350, 159, PALETTE["cream"], "#E0D4ED")
        self.canvas.create_oval(179, 164, 191, 176, fill=PALETTE["cream"], outline="#E0D4ED", tags=("cloud", "cloud_tail"))
        self.canvas.create_oval(167, 185, 175, 193, fill=PALETTE["cream"], outline="#E0D4ED", tags=("cloud", "cloud_tail"))
        self.canvas.create_text(272, 29, tags=("cloud", "cloud_content"), text="Water time?", fill=PALETTE["ink"], font=("Segoe UI", -15, "bold"))
        self.canvas.create_text(272, 49, tags=("cloud", "cloud_content"), text=f"Today: {self.today_total_cache} ml", fill=PALETTE["muted"], font=("Segoe UI", -13))
        for x, amount, tag, color in ((204,100,"amount_100",PALETTE["teal"]),(251,200,"amount_200","#69B8E8"),(298,300,"amount_300",PALETTE["purple"])):
            self._answer_button(x, 66, x+42, 91, f"{amount}", color, color, tag)
            self.canvas.tag_bind(tag, "<Button-1>", lambda event, ml=amount: self.record_water(ml, event))
        self._answer_button(204, 102, 258, 127, "Not yet", "#746F86", "#746F86", "not_yet")
        self._answer_button(264, 102, 340, 127, "10 min", PALETTE["purple"], PALETTE["purple_dark"], "water_snooze")
        self.canvas.tag_bind("not_yet", "<Button-1>", self.answer_not_yet)
        self.canvas.tag_bind("water_snooze", "<Button-1>", self.snooze_water)
        self.canvas.create_text(272, 141, tags=("cloud", "cloud_content"), text="Amount in ml", fill=PALETTE["muted"], font=("Segoe UI", -13))
        elapsed = (datetime.now() - self.attention_started_at).total_seconds() if self.attention_started_at else 0
        if elapsed < 0.88:
            image = self._pack_image("jump",index=min(7,int(elapsed/0.11)))
            available = max(0, self.pet_y - self._screen_bounds()[1])
            y = 234-int(min(28, available)*math.sin(elapsed/0.88*math.pi))
        elif elapsed < 1.68:
            image = self._pack_image("wave",index=min(3,int((elapsed-0.88)/0.2)))
            y = 234
        else:
            image = self._image(f"offer_{min(7, int((elapsed-1.68) / 0.28))}")
            y = 234
        self.canvas.create_image(90, y, image=image)

    def _answer_button(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        label: str,
        fill: str,
        outline: str,
        tag: str,
    ) -> None:
        tags = (tag, "answer_button", "cloud", "cloud_content")
        self._rounded_rectangle(
            x1,
            y1,
            x2,
            y2,
            11,
            fill=fill,
            outline=outline,
            width=1,
            tags=tags,
        )
        pixels = 14
        while pixels > 12 and tkfont.Font(family="Segoe UI", size=-pixels, weight="bold").measure(label) > x2-x1-6:
            pixels -= 1
        self.canvas.create_text(
            (x1 + x2) // 2,
            (y1 + y2) // 2,
            text=label,
            fill="white",
            font=("Segoe UI", -pixels, "bold"),
            tags=tags,
        )

    def _small_bubble(
        self,
        message: str,
        fill: str,
        text_color: str,
    ) -> None:
        self._cloud_shape(self.canvas, 20, 5, SMALL_WIDTH - 20, 44, fill, text_color)
        self.canvas.create_text(
            SMALL_WIDTH // 2,
            24,
            text=message,
            fill=text_color,
            font=(
                "Segoe UI Variable Display",
                9,
                "bold",
            ),
            justify="center",
            width=SMALL_WIDTH - 54,
        )

    def _rounded_rectangle(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        radius: int,
        **kwargs,
    ) -> int:
        points = [
            x1 + radius,
            y1,
            x2 - radius,
            y1,
            x2,
            y1,
            x2,
            y1 + radius,
            x2,
            y2 - radius,
            x2,
            y2,
            x2 - radius,
            y2,
            x1 + radius,
            y2,
            x1,
            y2,
            x1,
            y2 - radius,
            x1,
            y1 + radius,
            x1,
            y1,
        ]
        return self.canvas.create_polygon(
            points,
            smooth=True,
            splinesteps=24,
            **kwargs,
        )

    def _apply_windows_11_backdrop(self, window: tk.Toplevel) -> None:
        if os.name != "nt":
            return
        try:
            window.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
            if not hwnd:
                hwnd = window.winfo_id()
            value = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
            )
            corner = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 33, ctypes.byref(corner), ctypes.sizeof(corner)
            )
            backdrop = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 38, ctypes.byref(backdrop), ctypes.sizeof(backdrop)
            )
        except (AttributeError, OSError, tk.TclError):
            pass

    def _studio_is_open(self) -> bool:
        window = getattr(self,"history_window",None)
        return bool(window is not None and window.winfo_exists() and window.winfo_viewable())

    def _hide_studio(self) -> None:
        if self.history_window is not None and self.history_window.winfo_exists():
            self._save_studio_settings()
            self.history_window.withdraw()
        self.was_hidden_for_fullscreen = False
        self.root.deiconify()

    def _launch_home_activity(self, callback) -> None:
        if self.history_window is not None and self.history_window.winfo_exists():
            self.history_window.withdraw()
        self.root.deiconify()
        self.root.lift()
        self.root.after(120, callback)

    def _preview_theme(self) -> None:
        key = self._current_theme()
        self._play_theme_scene(key)
        self._show_chatter(THEMES[key][4][0], seconds=5)

    def _theme_settings_changed(self) -> None:
        try:
            self.birthday.set(valid_birthday(self.birthday.get()))
            minutes=int(self.theme_activity_minutes.get())
            if not 5<=minutes<=120:
                raise ValueError("Scene interval must be 5 to 120 minutes.")
        except (ValueError,tk.TclError) as error:
            self.theme_feedback.set(str(error))
            return
        self._save_settings()
        if hasattr(self,"desktop_effects"):self.desktop_effects.stop()
        self.next_theme_activity=datetime.now()+timedelta(minutes=self.theme_activity_minutes.get())
        if self.idle_mood.startswith("theme:"):
            self.idle_mood="";self.idle_mood_until=None
        self.theme_feedback.set(f"Active: {THEMES[self._current_theme()][0]}. Changes saved.")
        self._refresh_theme_activities()
        self._draw()

    def _build_themes_page(self, page) -> None:
        body = page
        self.themes_canvas = self.home_pages[6].canvas
        ttk.Label(body, text="Seasons & celebrations", style="Hero.TLabel").pack(anchor="w")
        ttk.Label(body, text="Costumes and full seasonal scenes: ghost play, pumpkin carving, flowers, dancing and more.",
                  style="Sub.TLabel", wraplength=510).pack(anchor="w", pady=(4,14))
        ttk.Checkbutton(body,text="Desktop fireworks and Holi colour puffs",variable=self.theme_effects_enabled,command=self._theme_settings_changed).pack(anchor="w",pady=(0,8))
        labels = {"Auto": "Auto", **{key: value[0] for key, value in THEMES.items()}}
        choice = tk.StringVar(value=labels[self.theme_mode.get()])
        ttk.Label(body, text="Theme", style="CardTitle.TLabel").pack(anchor="w")
        box = ttk.Combobox(body, textvariable=choice, values=tuple(labels.values()), state="readonly", width=29)
        box.pack(anchor="w", pady=6)
        def selected(event=None):
            self.theme_mode.set(next(key for key,label in labels.items() if label == choice.get()))
            self._theme_settings_changed()
        box.bind("<<ComboboxSelected>>", selected)
        self.theme_preview_button = ttk.Button(body, text="Preview celebration", command=lambda: self._launch_home_activity(self._preview_theme))
        self.theme_preview_button.pack(anchor="w", pady=6)
        for label, variable, options in (("Season calendar", self.theme_hemisphere, ("Northern","Southern")),
                                         ("Thanksgiving", self.thanksgiving_region, ("US","Canada"))):
            row = ttk.Frame(body)
            row.pack(fill="x", pady=4)
            ttk.Label(row, text=label, width=20).pack(side="left")
            entry = ttk.Combobox(row, textvariable=variable, values=options, state="readonly", width=14)
            entry.pack(side="left")
            entry.bind("<<ComboboxSelected>>", lambda event: self._theme_settings_changed())
        row = ttk.Frame(body)
        row.pack(fill="x", pady=8)
        ttk.Label(row, text="Your birthday (MM-DD)", width=24).pack(side="left")
        ttk.Entry(row, textvariable=self.birthday, width=9).pack(side="left")
        ttk.Button(row, text="Save", command=self._theme_settings_changed).pack(side="left", padx=8)
        ttk.Label(body, text="Optional. No birth year needed. February 29 celebrates on February 28 in other years.",
                  style="CardSub.TLabel", wraplength=510).pack(anchor="w")
        ttk.Checkbutton(body, text="Seasonal scenes when free", variable=self.theme_activity_enabled,
                        command=self._theme_settings_changed).pack(anchor="w", pady=8)
        row = ttk.Frame(body)
        row.pack(fill="x", pady=4)
        ttk.Label(row,text="Scene interval (minutes)",width=24).pack(side="left")
        ttk.Spinbox(row,from_=5,to=120,textvariable=self.theme_activity_minutes,width=6,
                    command=self._theme_settings_changed).pack(side="left")
        ttk.Button(row,text="Save",command=self._theme_settings_changed).pack(side="left",padx=8)
        ttk.Label(body,text="Scenes wait for reminders, feeding, drag and Home. Roaming resumes after each scene.",
                  style="CardSub.TLabel",wraplength=510).pack(anchor="w",pady=4)
        ttk.Label(body, text="Auto themes to include", style="CardTitle.TLabel").pack(anchor="w", pady=(12,6))
        options = ttk.Frame(body)
        options.pack(fill="x")
        for i, (key, variable) in enumerate(self.theme_enabled.items()):
            ttk.Checkbutton(options, text=THEMES[key][0], variable=variable,
                            command=self._theme_settings_changed).grid(row=i//2, column=i%2, sticky="w", padx=(0,12), pady=3)
        ttk.Label(body, text="Birthday wins over festivals; festivals win over seasonal themes. Manual choice stays until you choose Auto.\nLunar dates: New Delhi / India, verified for 2026–2027. Choose local dates below if your family follows another calendar. Later years need updated dates or a manual theme.",
                  style="CardSub.TLabel", wraplength=510).pack(anchor="w", pady=14)
        ttk.Label(body, text="Custom festival dates", style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(body, text="One range per line: YYYY-MM-DD / YYYY-MM-DD. Saves all ranges for this festival. Blank restores the built-in calendar. A range can be at most 32 days.",
                  style="CardSub.TLabel", wraplength=510).pack(anchor="w", pady=6)
        festival = tk.StringVar(value=THEMES[LUNAR_KEYS[0]][0])
        festival_box = ttk.Combobox(body, textvariable=festival, values=tuple(THEMES[key][0] for key in LUNAR_KEYS), state="readonly", width=28)
        festival_box.pack(anchor="w", pady=5)
        editor = tk.Text(body, height=4, width=43, bg=GLASS["surface_hover"], fg=GLASS["text"],
                         insertbackground=GLASS["text"], font=("Segoe UI", 10), relief="flat")
        editor.pack(anchor="w", pady=5)
        def key_for_selection():
            return next(key for key in LUNAR_KEYS if THEMES[key][0] == festival.get())
        def load_dates(event=None):
            key = key_for_selection()
            ranges = self.settings.get("festival_dates", {}).get(key)
            if ranges is None:
                ranges = [(a.isoformat(),b.isoformat()) for a,b in festival_ranges(key,datetime.now().year)]
            editor.delete("1.0", "end")
            editor.insert("1.0", "\n".join(f"{a} / {b}" for a,b in ranges))
        def save_dates():
            raw = editor.get("1.0", "end").strip()
            pairs = []
            try:
                for line in raw.splitlines():
                    pair = [value.strip() for value in line.split("/")]
                    if len(pair) != 2:
                        raise ValueError
                    start, end = (datetime.strptime(value,"%Y-%m-%d").date() for value in pair)
                    if not 0 <= (end-start).days <= 31:
                        raise ValueError
                    pairs.append([start.isoformat(),end.isoformat()])
            except ValueError:
                self.theme_feedback.set("Use YYYY-MM-DD / YYYY-MM-DD; end must follow start within 32 days.")
                return
            dates = self.settings.setdefault("festival_dates", {})
            if pairs:
                dates[key_for_selection()] = pairs
            else:
                dates.pop(key_for_selection(), None)
            self._theme_settings_changed()
        festival_box.bind("<<ComboboxSelected>>", load_dates)
        load_dates()
        ttk.Button(body, text="Save festival dates", command=save_dates).pack(anchor="w", pady=6)
        ttk.Label(body, textvariable=self.theme_feedback, style="CardSub.TLabel", wraplength=510).pack(anchor="w", pady=(6,16))

    def _start_edge_activity(self, action: str) -> None:
        if self.prompt_visible or self.dragging:
            return
        self.idle_mood = ""
        self.current_action = None
        self.pending_edge_action = action
        self._choose_edge_destination()

    def _show_modern_history(self) -> None:
        if self.history_window is not None and self.history_window.winfo_exists():
            self._refresh_history()
            self.history_window.deiconify()
            self._refresh_theme_activities()
            if not self.prompt_visible and not self.active_alert_kind:
                self._close_chatter_card()
                self.root.withdraw()
            self.history_window.update_idletasks()
            self.history_window.lift()
            self.history_window.focus_force()
            return

        window = tk.Toplevel(self.root)
        self.history_window = window
        window.title(f"{self.pet_name.get()} · Panda Home v{APP_VERSION}")
        screen_width = window.winfo_screenwidth()
        screen_height = window.winfo_screenheight()
        studio_width = min(1120, max(1, screen_width - 48))
        studio_height = min(840, max(1, screen_height - 88))
        studio_x = max(20, (screen_width - studio_width) // 2)
        studio_y = max(20, (screen_height - studio_height) // 2)
        window.geometry(
            f"{studio_width}x{studio_height}{studio_x:+d}{studio_y:+d}"
        )
        window.minsize(min(660, studio_width), min(440, studio_height))
        window.configure(bg=GLASS["window"])
        window.protocol("WM_DELETE_WINDOW", self._hide_studio)
        window.bind("<Escape>", lambda _event: self._hide_studio())

        style = ttk.Style(window)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        label_font = ("Segoe UI Variable Text", 10)
        style.configure("TFrame", background=GLASS["surface"])
        style.configure("Glass.TFrame", background=GLASS["surface"])
        style.configure("Rail.TFrame", background=GLASS["rail"])
        style.configure("Studio.TFrame", background=GLASS["surface"])
        style.configure("TLabel", background=GLASS["surface"], foreground=GLASS["text"], font=label_font)
        style.configure("Hero.TLabel", background=GLASS["surface"], foreground=GLASS["text"], font=("Segoe UI Variable Display", 23, "bold"))
        style.configure("Sub.TLabel", background=GLASS["surface"], foreground=GLASS["muted"], font=label_font)
        style.configure("CardTitle.TLabel", background=GLASS["surface"], foreground=GLASS["text"], font=("Segoe UI Variable Display", 15, "bold"))
        style.configure("CardSub.TLabel", background=GLASS["surface"], foreground=GLASS["muted"], font=("Segoe UI Variable Text", 9))
        style.configure("Accent.TButton", background=GLASS["accent"], foreground=GLASS["text"], borderwidth=0, padding=(14, 9), font=("Segoe UI Variable Text", 9, "bold"))
        style.map("Accent.TButton", background=[("active", GLASS["accent_hover"])])
        style.configure("TButton", background=GLASS["surface_hover"], foreground=GLASS["text"], borderwidth=0, padding=(12, 8), font=("Segoe UI Variable Text", 9))
        style.map("TButton", background=[("active", GLASS["border"])])
        style.configure("TCheckbutton", background=GLASS["surface"], foreground=GLASS["text"], padding=(0, 4), font=("Segoe UI Variable Text", 9))
        style.map("TCheckbutton", background=[("active", GLASS["surface"])], foreground=[("active", GLASS["text"])])
        style.configure("TLabelframe", background=GLASS["surface"], foreground=GLASS["muted"], bordercolor=GLASS["border"], relief="solid")
        style.configure("TLabelframe.Label", background=GLASS["surface"], foreground=GLASS["muted"], font=("Segoe UI Variable Text", 9, "bold"))
        style.configure("TEntry", fieldbackground=GLASS["surface_hover"], foreground=GLASS["text"], bordercolor=GLASS["border"], lightcolor=GLASS["border"], darkcolor=GLASS["border"], insertcolor=GLASS["text"], padding=8)
        style.configure("TCombobox", fieldbackground=GLASS["surface_hover"], foreground=GLASS["text"], background=GLASS["surface_hover"], arrowcolor=GLASS["muted"], bordercolor=GLASS["border"], padding=7)
        style.map("TCombobox", fieldbackground=[("readonly", GLASS["surface_hover"])], foreground=[("readonly", GLASS["text"])])
        style.configure("Treeview", background=GLASS["surface"], fieldbackground=GLASS["surface"], foreground=GLASS["text"], borderwidth=0, rowheight=31, font=("Segoe UI Variable Text", 9))
        style.map("Treeview", background=[("selected", GLASS["accent"])], foreground=[("selected", GLASS["text"])])
        style.configure("Treeview.Heading", background=GLASS["surface_hover"], foreground=GLASS["muted"], relief="flat", padding=7, font=("Segoe UI Variable Text", 9, "bold"))
        style.map("Treeview.Heading", background=[("active", GLASS["border"])])

        configure_studio(style)

        shell = tk.Frame(window, bg=GLASS["window"])
        shell.pack(fill="both", expand=True, padx=1, pady=1)
        rail_font = tkfont.Font(window, family="Segoe UI Variable Text", size=10)
        rail_title_font = tkfont.Font(window, family="Segoe UI Variable Display", size=15, weight="bold")
        rail_width = max(194, rail_font.measure("Seasons & festivals") + 76, rail_title_font.measure("Water Panda") + 36)
        rail = tk.Frame(shell, width=rail_width, bg=GLASS["rail"])
        rail.grid(row=0, column=0, sticky="ns")
        rail.pack_propagate(False)
        content = tk.Frame(shell, bg=GLASS["surface"])
        content.grid(row=0, column=1, sticky="nsew")
        shell.columnconfigure(1, weight=1, minsize=1)
        shell.rowconfigure(0, weight=1)

        tk.Label(rail, text="◒", bg=GLASS["rail"], fg=GLASS["accent"], font=("Segoe UI", 24)).pack(anchor="w", padx=18, pady=(24, 4))
        tk.Label(rail, text="Water Panda", bg=GLASS["rail"], fg=GLASS["text"], font=("Segoe UI Variable Display", 15, "bold")).pack(anchor="w", padx=18)
        tk.Label(rail, text=f"v{APP_VERSION} · Your quiet companion", bg=GLASS["rail"], fg=GLASS["muted"], font=("Segoe UI", 10), wraplength=rail_width-36, justify="left").pack(anchor="w", padx=18, pady=(2, 20))

        page_host = tk.Frame(content, bg=GLASS["surface"])
        page_host.pack(fill="both", expand=True, padx=26, pady=24)
        self.home_pages = [HomePage(page_host, GLASS["surface"], fit_width=index in (0, 1)) for index in range(7)]
        overview_frame, history_frame, reminder_frame, pet_frame, activities_frame, behavior_frame, themes_page = [page.body for page in self.home_pages]
        self.behavior_canvas = self.home_pages[5].canvas
        self._build_themes_page(themes_page)
        pages = self.home_pages
        for page in pages:
            page.place(relx=0, rely=0, relwidth=1, relheight=1)

        nav_page = HomePage(rail, GLASS["rail"], style="Rail.TFrame", padding=(0,0,0,4))
        self.nav_page = nav_page
        nav_page.pack(fill="both", expand=True)
        nav_buttons: list[tk.Button] = []
        for label in ("Home", "Water history", "Reminders", "Panda settings", "Panda activities", "Behaviour", "Seasons & festivals"):
            button = tk.Button(
                nav_page.body,
                text=label,
                anchor="w",
                bd=0,
                relief="flat",
                bg=GLASS["rail"],
                fg=GLASS["muted"],
                activebackground=GLASS["surface_hover"],
                activeforeground=GLASS["text"],
                font=("Segoe UI Variable Text", 10),
                padx=16,
                pady=13,
                cursor="hand2",
                highlightthickness=0,
            )
            button.pack(fill="x", padx=10, pady=2)
            nav_buttons.append(button)
        switcher = StudioPageSwitcher(pages, nav_buttons)
        self.studio_notebook = switcher
        for index, button in enumerate(nav_buttons):
            button.configure(command=lambda selected=index: switcher.select(selected))

        self.memories_label = tk.Label(
            rail,
            text=self._memory_text(),
            bg=GLASS["rail"],
            fg=GLASS["muted"],
            font=("Segoe UI Variable Text", 8),
            justify="left",
            wraplength=132,
        )
        self.memories_label.pack(side="bottom", anchor="w", padx=18, pady=(0, 20))

        self.companion_card = CompanionCard(overview_frame, self)
        self.companion_card.pack(fill="x", pady=(0, 14))
        quick = ttk.Frame(overview_frame)
        quick.pack(fill="x", pady=(0, 14))
        ttk.Label(quick, text="Log a sip", style="Sub.TLabel").pack(side="left", padx=(0, 16))
        for amount in (100, 200, 300):
            ttk.Button(quick, text=f"+ {amount} ml", style="Accent.TButton" if amount == 200 else "TButton",
                       command=lambda ml=amount: self._log_home_water(ml)).pack(side="left", padx=(0, 8))
        self.today_label = ttk.Label(overview_frame, text="Today · 0 ml", style="CardTitle.TLabel")
        self.today_label.pack(anchor="w")
        self.summary_label = ttk.Label(overview_frame, text="Your last seven days", style="CardSub.TLabel")
        self.summary_label.pack(anchor="w", pady=(4, 8))
        self.chart_canvas = tk.Canvas(overview_frame, height=150, bg=GLASS["surface"], highlightthickness=0)
        self.chart_canvas.pack(fill="x", pady=(0, 12))
        self.chart_canvas.bind("<Configure>", lambda e: self._draw_week_chart(getattr(self, "_week_totals", {})))
        ttk.Label(overview_frame, text="Recent sips", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 10))
        self.entry_tree = ttk.Treeview(overview_frame, columns=("time", "amount"), show="headings", height=3)
        self.entry_tree.heading("time", text="RECORDED AT")
        self.entry_tree.heading("amount", text="AMOUNT")
        self.entry_tree.column("time", width=330, anchor="w")
        self.entry_tree.column("amount", width=110, anchor="center")
        self.entry_tree.pack(fill="x")

        ttk.Label(history_frame, text="Water history", style="Hero.TLabel").pack(anchor="w")
        ttk.Label(history_frame, text="Every check-in stays on this device.", style="Sub.TLabel").pack(anchor="w", pady=(2, 18))
        self.daily_tree = ttk.Treeview(history_frame, columns=("date", "total", "count"), show="headings", height=13)
        self.daily_tree.heading("date", text="Date")
        self.daily_tree.heading("total", text="Total")
        self.daily_tree.heading("count", text="Water moments")
        self.daily_tree.column("date", width=220, anchor="w")
        self.daily_tree.column("total", width=120, anchor="center")
        self.daily_tree.column("count", width=140, anchor="center")
        self.daily_tree.pack(fill="both", expand=True, pady=(0, 14))
        history_controls = ttk.Frame(history_frame, style="Glass.TFrame")
        history_controls.pack(fill="x")
        self.undo_button = ttk.Button(history_controls, text="Undo latest", command=self.undo_latest_entry)
        self.undo_button.pack(side="left")
        ttk.Button(history_controls, text="Export CSV", command=self.export_history).pack(side="left", padx=8)
        ttk.Label(history_frame, textvariable=self.history_feedback_var, style="CardSub.TLabel", wraplength=500).pack(anchor="w",pady=8)

        ttk.Label(reminder_frame, text="Reminders", style="Hero.TLabel").pack(anchor="w")
        ttk.Label(reminder_frame, text="Personal alerts delivered by your panda.", style="Sub.TLabel").pack(anchor="w", pady=(2, 18))
        self._build_reminder_tab(reminder_frame)

        ttk.Label(pet_frame, text="Panda settings", style="Hero.TLabel").pack(anchor="w")
        ttk.Label(pet_frame, text="Keep the companion calm, playful or somewhere between.", style="Sub.TLabel").pack(anchor="w", pady=(2, 22))
        ttk.Label(pet_frame, text="Pet name", style="CardTitle.TLabel").pack(anchor="w")
        self.name_entry = ttk.Entry(pet_frame, textvariable=self.pet_name, width=28)
        self.name_entry.pack(anchor="w", pady=(6, 18))
        self.name_entry.bind("<FocusOut>", lambda _event: self._save_studio_settings())
        ttk.Label(pet_frame, text="Personality", style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(pet_frame, text="Personality changes walking speed and chatter. Set timing in Behaviour.", style="CardSub.TLabel").pack(anchor="w", pady=(2, 7))
        personality_box = ttk.Combobox(pet_frame, textvariable=self.personality, values=("Calm", "Balanced", "Playful"), state="readonly", width=18)
        personality_box.pack(anchor="w", pady=(0, 18))
        personality_box.bind("<<ComboboxSelected>>", lambda _event: self._save_studio_settings())
        ttk.Checkbutton(pet_frame, text="Let the panda wander around my screens", variable=self.roam_enabled, command=self._toggle_roaming).pack(anchor="w", pady=3)
        ttk.Checkbutton(pet_frame, text="Play one gentle sound with reminders", variable=self.sound_enabled, command=self._settings_changed).pack(anchor="w", pady=3)
        ttk.Checkbutton(pet_frame, text="Hide the panda while an app is fullscreen", variable=self.hide_fullscreen, command=self._settings_changed).pack(anchor="w", pady=3)
        movement_card = ttk.LabelFrame(pet_frame, text="Movement reminder", padding=14)
        movement_card.pack(fill="x", pady=(18, 0))
        ttk.Checkbutton(movement_card, text="Remind me to stand and stretch", variable=self.movement_enabled, command=self._movement_settings_changed).pack(side="left")
        ttk.Label(movement_card, text="Every").pack(side="left", padx=(18, 5))
        movement_box = ttk.Combobox(movement_card, textvariable=self.movement_minutes, values=(30, 45, 60, 90, 120), width=5, state="readonly")
        movement_box.pack(side="left")
        movement_box.bind("<<ComboboxSelected>>", lambda _event: self._movement_settings_changed())
        ttk.Label(movement_card, text="minutes").pack(side="left", padx=(5, 0))

        ttk.Label(behavior_frame, text="Behaviour and timing", style="Hero.TLabel").pack(anchor="w")
        ttk.Label(behavior_frame, text="Reminders take priority. Activities wait until the panda is free.", style="Sub.TLabel").pack(anchor="w", pady=(4,18))

        water_card = ttk.LabelFrame(behavior_frame, text="Water reminder hours", padding=12)
        water_card.pack(fill="x", pady=(0, 16))
        ttk.Checkbutton(water_card, text="Only ask during these hours", variable=self.water_window_enabled,
                        command=self._water_schedule_settings_changed).pack(anchor="w")
        time_row = ttk.Frame(water_card)
        time_row.pack(fill="x", pady=8)
        for label, variable in (("From", self.water_start), ("Until", self.water_end)):
            ttk.Label(time_row, text=label).pack(side="left", padx=(0,6))
            entry = ttk.Entry(time_row, textvariable=variable, width=9)
            entry.pack(side="left", padx=(0,12))
            entry.bind("<FocusOut>", lambda event: self._water_schedule_settings_changed())
            entry.bind("<Return>", lambda event: self._water_schedule_settings_changed())
        ttk.Button(time_row, text="Save hours", command=self._water_schedule_settings_changed).pack(side="left")
        ttk.Label(water_card, text="Every 30 minutes inside this window. Water now works anytime.",
                  style="CardSub.TLabel", wraplength=540).pack(anchor="w")
        ttk.Label(water_card, textvariable=self.water_schedule_feedback,
                  style="CardSub.TLabel", wraplength=540).pack(anchor="w")

        ttk.Checkbutton(behavior_frame, text="Ask for bamboo when hungry", variable=self.hunger_enabled, command=self._behavior_settings_changed).pack(anchor="w",pady=3)
        ttk.Checkbutton(behavior_frame, text="Sleep when the computer is inactive", variable=self.sleep_enabled, command=self._behavior_settings_changed).pack(anchor="w", pady=3)
        ttk.Checkbutton(behavior_frame, text="Night rest, even while I work", variable=self.night_enabled, command=self._night_settings_changed).pack(anchor="w", pady=3)
        night_row = ttk.Frame(behavior_frame, style="Glass.TFrame")
        night_row.pack(fill="x", pady=8)
        for label, variable in (("Sleep at", self.night_start), ("Wake at", self.night_end)):
            ttk.Label(night_row, text=label).pack(side="left", padx=(0, 6))
            entry = ttk.Entry(night_row, textvariable=variable, width=7)
            entry.pack(side="left", padx=(0, 12))
            entry.bind("<FocusOut>", lambda _event: self._night_settings_changed())
            entry.bind("<Return>", lambda _event: self._night_settings_changed())
        ttk.Label(behavior_frame, text="Use HH:MM. Quiet check-ins return to sleep; personal and water reminders still take priority.", style="Sub.TLabel", wraplength=500).pack(anchor="w")
        ttk.Label(behavior_frame, textvariable=self.night_feedback, style="Sub.TLabel", wraplength=500).pack(anchor="w")
        for label, variable, options in (
            ("Night corner", self.night_corner, ("Nearest", "Bottom left", "Bottom right")),
            ("Night check-in (minutes)", self.night_check_minutes, (10,15,20,30,45,60)),
            ("Cursor behavior", self.cursor_mode, ("Off","Follow","Avoid")),
            ("Ask for bamboo every (minutes)", self.hunger_minutes, (15,30,60,90,120,180,240,360)),
            ("Walk frame duration (milliseconds)", self.walk_frame_ms, (100,140,180,220,260,300)),
            ("Rest between walks (seconds)", self.roam_rest_seconds, (30,60,90,180,300,600)),
            ("Yawn after inactivity (seconds)", self.yawn_after_seconds, (30,60,90,120)),
            ("Sleep after inactivity (minutes)", self.sleep_after_minutes, (2,3,5,10,30,60)),
            ("Automatic activity", self.auto_activity, ("Organic routine","Gentle routine","Selected routine","Manual only") + tuple(ACTIVITY_LABELS[key] for key in ROUTINE_ACTIVITIES)),
            ("Activity interval (minutes)", self.activity_minutes, (1,3,5,10,15,30,60)),
        ):
            row = ttk.Frame(behavior_frame, style="Glass.TFrame")
            row.pack(fill="x", pady=8)
            ttk.Label(row, text=label, width=32).pack(side="left")
            box = ttk.Combobox(row, textvariable=variable, values=options, state="readonly", width=16)
            box.pack(side="left")
            box.bind("<<ComboboxSelected>>", lambda _event: self._behavior_settings_changed())
        ttk.Label(behavior_frame, text="Organic routine shuffles your checked activities without immediate repeats.\nTiming varies with personality. Selected routine plays the same choices in order.", style="Sub.TLabel", wraplength=500).pack(anchor="w", pady=12)
        ttk.Checkbutton(behavior_frame,text="Allow automatic mirror surprises and gentle pranks",variable=self.pranks_enabled,command=self._behavior_settings_changed).pack(anchor="w",pady=5)
        ttk.Label(behavior_frame,text="Organic routine includes these when enabled. Pranks wait at least 15 minutes between performances. Manual buttons always work.",style="Sub.TLabel",wraplength=500).pack(anchor="w",pady=5)
        routine_choices = ttk.Frame(behavior_frame,style="Glass.TFrame")
        routine_choices.pack(fill="x")
        for i,(key,enabled) in enumerate(self.routine_enabled.items()):
            ttk.Checkbutton(routine_choices,text=ACTIVITY_LABELS[key],variable=enabled,command=self._behavior_settings_changed).grid(row=i//3,column=i%3,sticky="w",padx=8,pady=3)


        ttk.Label(activities_frame, text="Panda activities", style="Hero.TLabel").pack(anchor="w")
        ttk.Label(
            activities_frame,
            text="Choose an activity and Panda Home will hide while your panda performs it.",
            style="Sub.TLabel",
        ).pack(anchor="w", pady=(2, 18))
        self.theme_activity_section = ttk.Frame(activities_frame, style="Glass.TFrame")
        self.theme_activity_section.pack(fill="x")
        ttk.Label(activities_frame, text="Everyday activities", style="CardTitle.TLabel").pack(anchor="w", pady=(4, 12))
        self.activity_buttons = []
        activity_grid = ttk.Frame(activities_frame, style="Glass.TFrame")
        activity_grid.pack(fill="both", expand=True)
        activities = tuple((label,lambda chosen=key:self._play_activity(chosen)) for key,label in ACTIVITY_LABELS.items())
        for index, (label, callback) in enumerate(activities):
            button = ttk.Button(
                activity_grid,
                text=label,
                command=lambda chosen=callback: self._launch_home_activity(chosen),
            )
            button.grid(
                row=index // 2,
                column=index % 2,
                sticky="ew",
                padx=(0 if index % 2 == 0 else 8, 0),
                pady=(0, 8),
            )
            self.activity_buttons.append(button)
        for column in range(2):
            activity_grid.columnconfigure(column, weight=1)
        self._refresh_theme_activities()

        bind_page_wheel(window, [*self.home_pages, nav_page])
        switcher.select(0)
        if not self.prompt_visible and not self.active_alert_kind:
            self._close_chatter_card()
            self.root.withdraw()
        window.update_idletasks()
        window.lift()
        window.focus_force()
        window.after(80, lambda: self._apply_windows_11_backdrop(window))
        self._refresh_history()

    def show_history(self) -> None:
        self._show_modern_history()

    def _legacy_show_history(self) -> None:
        if (
            self.history_window is not None
            and self.history_window.winfo_exists()
        ):
            self._refresh_history()
            self.history_window.deiconify()
            self.history_window.lift()
            return

        window = tk.Toplevel(self.root)
        self.history_window = window
        window.title(f"{self.pet_name.get()} · Care Studio")
        window.geometry("590x690")
        window.minsize(540, 590)
        window.configure(bg=PALETTE["lavender"])
        window.attributes("-topmost", True)

        style = ttk.Style(window)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Studio.TFrame", background=PALETTE["cream"])
        style.configure(
            "Hero.TLabel",
            background=PALETTE["lavender"],
            foreground=PALETTE["ink"],
            font=("Segoe UI", 20, "bold"),
        )
        style.configure(
            "Sub.TLabel",
            background=PALETTE["lavender"],
            foreground=PALETTE["muted"],
            font=("Segoe UI", 9),
        )
        style.configure(
            "CardTitle.TLabel",
            background=PALETTE["cream"],
            foreground=PALETTE["ink"],
            font=("Segoe UI", 15, "bold"),
        )
        style.configure(
            "CardSub.TLabel",
            background=PALETTE["cream"],
            foreground=PALETTE["muted"],
            font=("Segoe UI", 9),
        )
        style.configure(
            "Accent.TButton",
            background=PALETTE["purple"],
            foreground="white",
            padding=(12, 7),
            font=("Segoe UI", 9, "bold"),
        )
        style.map("Accent.TButton", background=[("active", PALETTE["purple_dark"])])
        style.configure("Treeview", rowheight=27, font=("Segoe UI", 9))
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))

        hero = ttk.Frame(window, padding=(22, 18, 22, 12))
        hero.pack(fill="x")
        hero.configure(style="Studio.TFrame")
        ttk.Label(
            hero,
            text=f"{self.pet_name.get()}’s care studio ✦",
            style="CardTitle.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            hero,
            text="Water history, movement breaks and the things you do not want to forget.",
            style="CardSub.TLabel",
        ).pack(anchor="w", pady=(3, 0))
        self.memories_label = ttk.Label(
            hero,
            text=self._memory_text(),
            style="CardSub.TLabel",
        )
        self.memories_label.pack(anchor="w", pady=(5, 0))

        container = ttk.Frame(window, padding=(18, 8, 18, 14))
        container.pack(fill="both", expand=True)
        container.configure(style="Studio.TFrame")

        notebook = ttk.Notebook(container)
        self.studio_notebook = notebook
        notebook.pack(fill="both", expand=True)

        overview_frame = ttk.Frame(notebook, padding=14, style="Studio.TFrame")
        history_frame = ttk.Frame(notebook, padding=12, style="Studio.TFrame")
        reminder_frame = ttk.Frame(notebook, padding=16, style="Studio.TFrame")
        pet_frame = ttk.Frame(notebook, padding=18, style="Studio.TFrame")
        notebook.add(overview_frame, text="  Overview  ")
        notebook.add(history_frame, text="  History  ")
        notebook.add(reminder_frame, text="  Reminders  ")
        notebook.add(pet_frame, text="  Pet & comfort  ")

        self.today_label = ttk.Label(
            overview_frame,
            text="Today · 0 ml",
            style="CardTitle.TLabel",
        )
        self.today_label.pack(anchor="w")
        self.summary_label = ttk.Label(
            overview_frame,
            text="Your last seven days",
            style="CardSub.TLabel",
        )
        self.summary_label.pack(anchor="w", pady=(2, 8))
        self.chart_canvas = tk.Canvas(
            overview_frame,
            height=150,
            bg=PALETTE["cream"],
            highlightthickness=0,
        )
        self.chart_canvas.pack(fill="x", pady=(0, 10))

        ttk.Label(
            overview_frame,
            text="Recent sips",
            style="CardTitle.TLabel",
        ).pack(anchor="w", pady=(4, 7))
        self.entry_tree = ttk.Treeview(
            overview_frame,
            columns=("time", "amount"),
            show="headings",
            height=7,
        )
        self.entry_tree.heading("time", text="Recorded at")
        self.entry_tree.heading("amount", text="Amount")
        self.entry_tree.column("time", width=315, anchor="w")
        self.entry_tree.column("amount", width=110, anchor="center")
        self.entry_tree.pack(fill="both", expand=True)

        self.daily_tree = ttk.Treeview(
            history_frame,
            columns=("date", "total", "count"),
            show="headings",
            height=13,
        )
        self.daily_tree.heading("date", text="Date")
        self.daily_tree.heading("total", text="Total")
        self.daily_tree.heading("count", text="Water moments")
        self.daily_tree.column("date", width=190, anchor="w")
        self.daily_tree.column("total", width=120, anchor="center")
        self.daily_tree.column("count", width=130, anchor="center")
        self.daily_tree.pack(fill="both", expand=True)

        self._build_reminder_tab(reminder_frame)

        ttk.Label(pet_frame, text="Pet name", style="CardTitle.TLabel").pack(anchor="w")
        self.name_entry = ttk.Entry(pet_frame, textvariable=self.pet_name, width=28)
        self.name_entry.pack(anchor="w", pady=(6, 18))
        self.name_entry.bind("<FocusOut>", lambda _event: self._save_studio_settings())

        ttk.Label(
            pet_frame,
            text="Your companion · Panda",
            style="CardTitle.TLabel",
        ).pack(anchor="w", pady=(0, 18))

        ttk.Label(pet_frame, text="Personality", style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(
            pet_frame,
            text="Personality changes walking speed and chatter. Set timing in Behaviour.",
            style="CardSub.TLabel",
        ).pack(anchor="w", pady=(2, 6))
        personality_box = ttk.Combobox(
            pet_frame,
            textvariable=self.personality,
            values=("Calm", "Balanced", "Playful"),
            state="readonly",
            width=18,
        )
        personality_box.pack(anchor="w", pady=(0, 18))
        personality_box.bind("<<ComboboxSelected>>", lambda _event: self._save_studio_settings())

        ttk.Checkbutton(
            pet_frame,
            text="Let the pet wander around my screens",
            variable=self.roam_enabled,
            command=self._toggle_roaming,
        ).pack(anchor="w", pady=4)
        ttk.Checkbutton(
            pet_frame,
            text="Play one gentle sound with reminders",
            variable=self.sound_enabled,
            command=self._settings_changed,
        ).pack(anchor="w", pady=4)
        ttk.Checkbutton(
            pet_frame,
            text="Hide the pet while an app is fullscreen",
            variable=self.hide_fullscreen,
            command=self._settings_changed,
        ).pack(anchor="w", pady=4)

        movement_card = ttk.LabelFrame(
            pet_frame,
            text="Movement reminder",
            padding=12,
        )
        movement_card.pack(fill="x", pady=(18, 0))
        ttk.Checkbutton(
            movement_card,
            text="Remind me to stand and stretch",
            variable=self.movement_enabled,
            command=self._movement_settings_changed,
        ).pack(side="left")
        ttk.Label(movement_card, text="Every").pack(side="left", padx=(18, 5))
        movement_box = ttk.Combobox(
            movement_card,
            textvariable=self.movement_minutes,
            values=(30, 45, 60, 90, 120),
            width=5,
            state="readonly",
        )
        movement_box.pack(side="left")
        movement_box.bind(
            "<<ComboboxSelected>>",
            lambda _event: self._movement_settings_changed(),
        )
        ttk.Label(movement_card, text="minutes").pack(side="left", padx=(5, 0))

        controls = ttk.Frame(container)
        controls.pack(fill="x", pady=(10, 0))
        ttk.Button(
            controls,
            text="Undo latest",
            command=self.undo_latest_entry,
        ).pack(side="left")
        ttk.Button(
            controls,
            text="Export CSV",
            command=self.export_history,
        ).pack(side="left", padx=8)
        ttk.Button(
            controls,
            text="Done",
            style="Accent.TButton",
            command=window.destroy,
        ).pack(side="right")

        self._refresh_history()

    def show_reminders(self) -> None:
        self.show_history()
        if self.studio_notebook is not None and self.studio_notebook.winfo_exists():
            self.studio_notebook.select(2)

    def _save_studio_settings(self) -> None:
        cleaned = self.pet_name.get().strip()[:18] or "Mochi"
        self.pet_name.set(cleaned)
        self.menu.entryconfigure(0, label="Open Panda Home")
        if self.history_window and self.history_window.winfo_exists():
            self.history_window.title(f"{cleaned} · Panda Home")
        self._save_settings()

    def _refresh_history(self) -> None:
        if (
            self.history_window is None
            or not self.history_window.winfo_exists()
            or self.daily_tree is None
            or self.entry_tree is None
        ):
            return

        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            daily_rows = connection.execute(
                """
                SELECT
                    substr(recorded_at, 1, 10) AS recorded_date,
                    SUM(millilitres) AS total_ml,
                    COUNT(*) AS entry_count
                FROM water_entries
                GROUP BY substr(recorded_at, 1, 10)
                ORDER BY recorded_date DESC
                LIMIT 60
                """
            ).fetchall()
            entry_rows = connection.execute(
                """
                SELECT recorded_at, millilitres
                FROM water_entries
                ORDER BY entry_id DESC
                LIMIT 100
                """
            ).fetchall()
            today_total = connection.execute(
                """
                SELECT COALESCE(SUM(millilitres), 0)
                FROM water_entries
                WHERE substr(recorded_at, 1, 10) = ?
                """,
                (datetime.now().date().isoformat(),),
            ).fetchone()[0]
            week_rows = connection.execute(
                """
                SELECT substr(recorded_at, 1, 10), SUM(millilitres)
                FROM water_entries
                WHERE substr(recorded_at, 1, 10) >= ?
                GROUP BY substr(recorded_at, 1, 10)
                """,
                ((datetime.now().date() - timedelta(days=6)).isoformat(),),
            ).fetchall()

        for item in self.daily_tree.get_children():
            self.daily_tree.delete(item)
        for recorded_date, total_ml, entry_count in daily_rows:
            try:
                friendly_date = datetime.fromisoformat(recorded_date).strftime(
                    "%a, %d %b %Y"
                )
            except ValueError:
                friendly_date = recorded_date
            self.daily_tree.insert(
                "",
                "end",
                values=(friendly_date, f"{total_ml} ml", entry_count),
            )

        for item in self.entry_tree.get_children():
            self.entry_tree.delete(item)
        for timestamp, millilitres in entry_rows:
            try:
                formatted_time = datetime.fromisoformat(timestamp).strftime(
                    "%d %b %Y, %I:%M %p"
                )
            except ValueError:
                formatted_time = timestamp
            self.entry_tree.insert(
                "",
                "end",
                values=(formatted_time, f"{millilitres} ml"),
            )

        if self.today_label is not None:
            self.today_label.configure(text="Your week" if hasattr(self, "companion_card") else f"Today · {today_total} ml")
        self.today_total_cache = int(today_total)
        week_total = sum(int(row[1]) for row in week_rows)
        active_days = len(week_rows)
        if self.summary_label is not None:
            if active_days:
                average = round(week_total / active_days)
                self.summary_label.configure(
                    text=(
                        f"Last 7 days · {week_total} ml total · "
                        f"{average} ml per active day"
                    )
                )
            else:
                self.summary_label.configure(
                    text="Your first logged sip will appear here."
                )
        self._draw_week_chart(dict(week_rows))
        self._refresh_reminders()

    def _log_home_water(self, millilitres):
        # A custom alert must stay active until the user handles it.
        if self.active_alert_kind:
            self.history_feedback_var.set("Handle your active reminder before logging water.")
            return
        self.prompt_visible = True
        self.record_water(millilitres)

    def _draw_week_chart(self, totals: dict[str, int]) -> None:
        self._week_totals = totals
        if self.chart_canvas is None or not self.chart_canvas.winfo_exists():
            return
        canvas = self.chart_canvas
        canvas.delete("all")
        width = max(160, canvas.winfo_width())
        days = [datetime.now().date() - timedelta(days=offset) for offset in range(6, -1, -1)]
        values = [max(0, int(totals.get(day.isoformat(), 0))) for day in days]
        maximum = max(1, *values)
        left, baseline = 16, 112
        slot = (width - 2 * left) / 7
        bar_width = min(46, slot * .58)
        for fraction in (0, .5, 1):
            y = baseline - 78 * fraction
            canvas.create_line(left, y, width-left, y, fill=GLASS["border"], dash=(2, 5))
        for index, (day, value) in enumerate(zip(days, values)):
            x = left + slot * (index + .5)
            if value:
                height = max(8, 78 * value / maximum)
                y = baseline - height
                fill = GLASS["accent"] if index == 6 else GLASS["aqua"]
                canvas.create_rectangle(x-bar_width/2, y+4, x+bar_width/2, baseline, fill=fill, outline="")
                canvas.create_oval(x-bar_width/2, y, x+bar_width/2, y+8, fill=fill, outline="")
                canvas.create_text(x, y-10, text=f"{value:,}", fill=GLASS["text"], font=("Segoe UI", 9, "bold"))
            else:
                canvas.create_oval(x-2, baseline-4, x+2, baseline, fill=GLASS["border"], outline="")
            canvas.create_text(x, 135, text=day.strftime("%a"), fill=GLASS["accent"] if index == 6 else GLASS["muted"], font=("Segoe UI", 9, "bold"))

    def _cancel_undo_confirmation(self) -> None:
        self.undo_confirmation_id = None
        button = getattr(self,"undo_button",None)
        if button is not None and button.winfo_exists():
            button.configure(text="Undo latest")

    def undo_latest_entry(self) -> None:
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            latest = connection.execute("SELECT entry_id, recorded_at, millilitres FROM water_entries ORDER BY entry_id DESC LIMIT 1").fetchone()
            if latest is None:
                self.history_feedback_var.set("There is no water entry to undo.")
                self._cancel_undo_confirmation()
                return
            entry_id, timestamp, millilitres = latest
            if getattr(self,"undo_confirmation_id",None) != entry_id:
                self.undo_confirmation_id = entry_id
                self.history_feedback_var.set(f"Remove the latest {millilitres} ml entry? Click Confirm undo within 10 seconds.")
                button = getattr(self,"undo_button",None)
                if button is not None and button.winfo_exists():
                    button.configure(text="Confirm undo")
                self.root.after(10000,self._cancel_undo_confirmation)
                return
            connection.execute("DELETE FROM water_entries WHERE entry_id = ?",(entry_id,))
        self._cancel_undo_confirmation()
        self.history_feedback_var.set("Latest entry removed.")
        self._refresh_history()

    def export_history(self) -> None:
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            rows = connection.execute(
                """
                SELECT recorded_at, millilitres
                FROM water_entries
                ORDER BY entry_id
                """
            ).fetchall()

        if not rows:
            self._show_chatter("No water history to export yet.", seconds=4)
            return

        destination = filedialog.asksaveasfilename(
            parent=self.history_window or self.root,
            title="Export water history",
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv")],
            initialfile=(
                f"water_history_{datetime.now():%Y%m%d}.csv"
            ),
        )
        if not destination:
            return

        with open(destination, "w", newline="", encoding="utf-8-sig") as file:
            writer = csv.writer(file)
            writer.writerow(["Recorded At", "Millilitres"])
            writer.writerows(rows)

        self.history_feedback_var.set("Water history exported.")

    def close(self) -> None:
        if hasattr(self,"desktop_effects"):self.desktop_effects.stop()
        self._save_settings()
        self._close_chatter_card()
        self.tray.stop()
        try:
            (self.settings_path.parent / "water_puppy.pid").unlink(missing_ok=True)
        except OSError:
            pass
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    if "--verify-ui" in sys.argv:
        from windows_ui_validation import run_validation
        output_index = sys.argv.index("--verify-ui") + 1
        output_path = Path(sys.argv[output_index]).resolve()
        enable_windows_dpi_awareness()
        run_validation(WaterPet, output_path)
        return
    try:
        enable_windows_dpi_awareness()
        install_and_restart_if_needed()
        ensure_single_instance(Path(__file__).resolve().parent)
        WaterPet().run()
    except SystemExit:
        raise
    except Exception as error:
        error_path = Path(__file__).resolve().parent / "startup_error.log"
        details = traceback.format_exc()
        try:
            error_path.write_text(details, encoding="utf-8")
        except OSError:
            pass
        try:
            emergency_root = tk.Tk()
            emergency_root.withdraw()
            messagebox.showerror(
                "Water Panda could not start",
                f"{error}\n\nA diagnostic file was saved as startup_error.log.",
                parent=emergency_root,
            )
            emergency_root.destroy()
        except tk.TclError:
            pass


if __name__ == "__main__":
    main()
