"""Exercise the packaged application on a Windows runner using isolated data."""
from __future__ import annotations

import ctypes
from contextlib import closing
import json
import math
import os
import sqlite3
import tempfile
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image, ImageGrab


def run_validation(pet_type, output_path: Path) -> None:
    output_path.mkdir(parents=True, exist_ok=True)
    report = {"platform": os.name, "checks": [], "screenshots": [], "passed": False}
    app = None
    previous_data = os.environ.get("WATER_PANDA_DATA_DIR")

    def check(name, condition):
        if not condition:
            raise AssertionError(name)
        report["checks"].append(name)
        (output_path / "progress.json").write_text(json.dumps(report),encoding="utf-8")

    def snapshot(name, window=None):
        target = window or app.root
        app.root.update_idletasks()
        target.update()
        if os.name == "nt":
            ctypes.windll.dwmapi.DwmFlush()
        bbox = (target.winfo_rootx(), target.winfo_rooty(),
                target.winfo_rootx() + target.winfo_width(),
                target.winfo_rooty() + target.winfo_height())
        try:
            image = ImageGrab.grab(bbox=bbox, all_screens=True)
            if len(image.getcolors(maxcolors=16) or []) == 1:
                raise RuntimeError("Capture is uniform; desktop capture unavailable")
            filename = f"{name}.png"
            image.save(output_path / filename)
            report["screenshots"].append(filename)
        except Exception as error:
            report.setdefault("capture_warnings", []).append(str(error))

    def clear_action():
        if hasattr(app,"desktop_effects"):app.desktop_effects.stop()
        app.prompt_visible = False
        app.active_alert_kind = ""
        app.active_alert_id = None
        app.state = "normal"
        app.sad_until = None
        app.idle_mood = ""
        app.idle_mood_until = None
        app.current_action = None
        app.pending_edge_action = None
        app.motion_mode = "idle"
        app.cursor_mode.set("Off")
        app.cursor_session_kind = ""
        app.cursor_session_until = None
        app._close_chatter_card()

    try:
        check("Windows runtime", os.name == "nt")
        with tempfile.TemporaryDirectory(prefix="water-panda-ui-", ignore_cleanup_errors=True) as data_dir:
            os.environ["WATER_PANDA_DATA_DIR"] = data_dir
            app = pet_type()
            report["startup_state"] = {
                "canvas_width": app.canvas.winfo_width(),
                "requested_width": app.width,
                "idle_mood": app.idle_mood,
                "chatter": app.chatter_text,
                "system_idle_seconds": app.system_idle_seconds_cache,
            }
            # This script acts as an active user. The runner can have been
            # idle for minutes while installing/building, which otherwise
            # opens a yawn cloud during the first root.update() and changes
            # the canvas from 180 to 360 before the baseline assertion.
            # Test the same fixed baseline without weakening its size check.
            app._system_idle_seconds = lambda: 0.0
            app.system_idle_seconds_cache = 0.0
            app.last_system_idle_check = datetime.now()
            app.user_was_inactive = False
            left, top, _, _ = app._screen_bounds()
            ctypes.windll.user32.SetCursorPos(left+5, top+5)
            app.sound_enabled.set(False)
            app.roam_enabled.set(False)
            app.sleep_enabled.set(False)
            app.night_enabled.set(False)
            # Startup may have already entered the clock-dependent night routine.
            # Apply the disabled setting now, rather than racing the next 40ms tick.
            app._update_night_behavior(datetime.now())
            app.movement_enabled.set(False)
            app.next_idle_activity = datetime.now() + timedelta(hours=1)
            app.next_reminder = datetime.now() + timedelta(hours=1)
            app.next_hunger = datetime.now() + timedelta(hours=1)
            app.next_chatter = datetime.now() + timedelta(hours=1)
            clear_action()
            app._draw()
            app.root.update()
            report["baseline_state"] = {
                "canvas_width": app.canvas.winfo_width(),
                "requested_width": app.width,
                "idle_mood": app.idle_mood,
                "chatter": app.chatter_text,
            }
            check("Panda widget initialized", app.canvas.winfo_width() == 180)
            report["tray_error"] = app.tray.error
            report["tray_icon_registered"] = app.tray.icon_added
            check("Tray message loop initialized", bool(app.tray.hwnd))
            snapshot("idle")

            # Exercise the actual organic dispatcher while ordinary roaming
            # is in progress, rather than only calling manual buttons.
            from organic_behavior import OrganicQueue
            import random
            app.auto_activity.set("Organic routine")
            app.pranks_enabled.set(True)
            app.organic_queue = OrganicQueue(random.Random(37))
            organic_seen = set()
            for index in range(len(app.routine_enabled)):
                clear_action()
                app.motion_mode = "walking"
                app.manual_motion_until = None
                app.next_idle_activity = datetime.now()-timedelta(seconds=1)
                app.next_prank = datetime.now()-timedelta(seconds=1)
                app._update_idle_mood(datetime.now())
                if not (app.idle_mood or app.pending_edge_action):
                    report['organic_dispatch_state'] = {
                        'night_active': app.night_active, 'night_enabled': app.night_enabled.get(),
                        'state': app.state, 'motion_mode': app.motion_mode,
                        'chatter': app.chatter_text, 'studio_open': app._studio_is_open(),
                    }
                organic_seen.add(app.last_routine_key)
                check(f"Organic action started from roaming: {app.last_routine_key}",bool(app.idle_mood or app.pending_edge_action))
            check("Organic queue reaches every everyday activity",organic_seen==set(app.routine_enabled))
            # Exercise the new complete performances through the same public
            # dispatcher as the activity buttons, then render their endings.
            from character_routines import STORIES, story_duration
            for key in STORIES:
                clear_action()
                app._play_activity(key)
                check(f"Character performance launches: {key}",app.idle_mood=="story:"+key)
                for fraction in (.15,.60,.95):
                    app.idle_mood_started_at=datetime.now()-timedelta(seconds=story_duration(key)*fraction)
                    app._draw();app.root.update_idletasks()
                    check(f"Character performance renders: {key}:{fraction}",
                          any(app.canvas.type(item)=="image" for item in app.canvas.find_all()))
                snapshot("character_"+key)
            clear_action()
            app.next_idle_activity = datetime.now()+timedelta(hours=1)
            app.night_enabled.set(True)
            # Include the runner's current local time so live GUI timer ticks
            # cannot cancel a synthetic overnight scenario during snapshots.
            clock = datetime.now()
            app.night_start.set((clock-timedelta(hours=1)).strftime("%H:%M"))
            app.night_end.set((clock+timedelta(hours=3)).strftime("%H:%M"))
            app.night_corner.set("Bottom right")
            app.night_phase = ""
            app.night_manual_until = None
            left,top,right,bottom = app._screen_bounds()
            app._move_root(right-188,bottom-192)
            app._update_night_behavior(clock)
            check("Night reaches selected corner",app.night_phase=="settle")
            app._update_night_behavior(clock+timedelta(seconds=4))
            check("Night sleeps while computer is active",app.idle_mood=="night_sleep")
            app.idle_mood_started_at=datetime.now()
            app._draw()
            snapshot("night_corner_sleep")
            app._update_night_behavior(app.night_next_check)
            check("Night performs brief check-in",app.idle_mood=="night_check")
            app.idle_mood_started_at=datetime.now()-timedelta(seconds=1)
            app._draw()
            snapshot("night_quiet_check_in")
            app._update_night_behavior(app.night_check_until+timedelta(seconds=1))
            check("Night returns to sleep",app.idle_mood=="night_sleep")
            app.show_prompt()
            app._update_night_behavior(clock+timedelta(minutes=30))
            check("Water reminder remains visible in night mode",app.prompt_visible)
            clear_action()
            app.night_enabled.set(False)
            app.night_active=False
            app.night_phase=""
            app.auto_activity.set("Manual only")
            app._move_root(300,300)

            # Inspect the *immediate* scene, without calling _draw or update:
            # old builds exposed a misplaced cached image until the next tick.
            app._move_root(300,300)
            app.root.update_idletasks()
            app.frame=0
            app._draw()
            def image_anchor():
                item=next(i for i in app.canvas.find_all() if app.canvas.type(i)=="image")
                x,y=app.canvas.coords(item)
                return (app.root.winfo_x()+x,app.root.winfo_y()+y)
            anchor=image_anchor()
            for i in range(20):
                app._show_chatter("Transition check",seconds=10)
                check(f"Immediate cloud opening keeps rendered anchor {i}",image_anchor()==anchor)
                app._close_chatter_card()
                check(f"Immediate cloud closing keeps rendered anchor {i}",image_anchor()==anchor)
            from tkinter import BooleanVar
            from threading import Timer
            menu_finished=BooleanVar(master=app.root,value=False)
            menu_observed=[]
            menu_position=[]
            gui_thread=ctypes.windll.kernel32.GetCurrentThreadId()
            detector=pet_type._context_menu_active.__globals__["windows_menu_active"]
            def inspect_and_dismiss_native_menu():
                try:
                    menu_observed.append(detector(gui_thread))
                    menu_position.append((app.pet_x,app.pet_y))
                finally:
                    ctypes.windll.user32.keybd_event(0x1B,0,0,0)
                    ctypes.windll.user32.keybd_event(0x1B,0,2,0)
            position=(app.pet_x,app.pet_y)
            timer=Timer(0.4,inspect_and_dismiss_native_menu)
            timer.daemon=True
            timer.start()
            app.menu.post(500,350)
            app.root.after(700,menu_finished.set,True)
            app.root.wait_variable(menu_finished)
            app.menu.unpost()
            app.menu.grab_release()
            check("Native Windows menu state detected",menu_observed==[True])
            check("Posted native menu holds panda position",menu_position==[position])
            check("Menu dismissal resumes behavior",not app._context_menu_active())

            app.show_prompt()
            app.attention_started_at = datetime.now() - timedelta(seconds=5)
            app._draw()
            snapshot("water_cloud")
            check("Water cloud is drawn on the panda canvas", len(app.canvas.find_all()) > 10)
            original_scaling = float(app.root.tk.call("tk", "scaling"))
            for percent in (100,125,150):
                app.root.tk.call("tk", "scaling", percent/100*96/72)
                app._draw()
                app.root.update_idletasks()
                for tag in ("amount_100","amount_200","amount_300","not_yet","water_snooze"):
                    shape,text = app.canvas.find_withtag(tag)
                    shape_box = app.canvas.bbox(shape)
                    text_box = app.canvas.bbox(text)
                    check(f"Water label fits at {percent}%: {tag}", text_box[0]>=shape_box[0] and text_box[2]<=shape_box[2])
                snapshot(f"water_text_scale_{percent}")
            app.root.tk.call("tk", "scaling", original_scaling)
            app.record_water(200)
            app.record_water(200)
            with closing(sqlite3.connect(app.database_path)) as db, db:
                row = db.execute("SELECT COUNT(*), SUM(millilitres) FROM water_entries").fetchone()
            check("Water response logs once", row == (1, 200))
            check("Water response bows", app.idle_mood == "bow")
            app.idle_mood_started_at = datetime.now()-timedelta(seconds=2.25)
            app.water_bow_started = app.idle_mood_started_at
            app._draw()
            check("Successful water entry triggers sip after bow", bool(app.canvas.find_withtag("lemon_sip")))
            snapshot("after_water")
            clear_action()
            app._play_activity("lemon_break")
            for n,t in enumerate((.2,.64,1.2,2.46)):
                app.idle_mood_started_at=datetime.now()-timedelta(seconds=t)
                app._draw()
                check(f"Desktop lemon scene frame {n}",bool(app.canvas.find_withtag("lemon_sip")))
                snapshot(f"lemon_{n}")
            with closing(sqlite3.connect(app.database_path)) as db:
                check("Playing Sip together does not log water", db.execute("SELECT COUNT(*),SUM(millilitres) FROM water_entries").fetchone()==(1,200))

            clear_action()
            app.show_prompt()
            app.answer_not_yet()
            due = app.next_reminder
            check("Not yet starts a bounded sad reaction", app.state == "sad" and app.sad_until is not None)
            app._update_water_response(datetime.now() + timedelta(seconds=9))
            check("Not yet recovers without pausing water", app.state == "normal" and app.next_reminder == due)
            clear_action()
            app.show_prompt()
            app.snooze_water()
            check("Water snooze sets ten minutes", 590 < (app.next_reminder - datetime.now()).total_seconds() <= 600)
            app.pause_reminders()
            check("Water pause sets one hour", app.reminders_paused_until is not None)
            app.resume_reminders()
            check("Water resume clears pause", app.reminders_paused_until is None)

            clear_action()
            app.water_window_enabled.set(True)
            app.water_start.set("9 AM")
            app.water_end.set("9 PM")
            app._water_schedule_settings_changed()
            check("Water hours normalize and save", app.water_start.get()=="09:00" and app.water_end.get()=="21:00")
            late = datetime(2026,10,5,22)
            app.show_prompt()
            app.water_prompt_manual = False
            app._enforce_water_window(late)
            check("Water hours close automatic offers", not app.prompt_visible and app.state=="normal")
            check("Water hours schedule next opening", app.next_reminder >= datetime(2026,10,6,9))
            app.show_prompt()
            check("Water now remains available outside hours", app.prompt_visible and app.water_prompt_manual)
            app.water_window_enabled.set(False)
            app.answer_not_yet()
            clear_action()
            app._play_activity("log")
            check("Log starts cheerful play without bored travel", app.idle_mood=="log_play" and not app.pending_edge_action)
            app.idle_mood_started_at=datetime.now()-timedelta(seconds=6)
            app._draw()
            snapshot("log_play")

            clear_action()
            app._show_general_alert("Stand and stretch", "Move with your panda", "movement")
            app._draw()
            snapshot("movement_cloud")
            app._snooze_active_alert()
            check("Movement snooze sets ten minutes", 590 < (app.next_movement_reminder - datetime.now()).total_seconds() <= 600)

            clear_action()
            now = datetime.now().astimezone()
            with closing(sqlite3.connect(app.database_path)) as db, db:
                reminder_id = db.execute("INSERT INTO personal_reminders(title,due_at,status,created_at) VALUES (?,?,?,?)",
                                         ("Meeting at 1 PM", (now-timedelta(minutes=1)).isoformat(timespec="seconds"),
                                          "scheduled", now.isoformat(timespec="seconds"))).lastrowid
            app.show_prompt()
            app._check_scheduled_reminders(datetime.now())
            check("Personal reminder preempts water without overlap", app.active_alert_kind == "personal" and not app.prompt_visible)
            check("Due personal reminder displays", app.active_alert_kind == "personal" and app.active_alert_id == reminder_id)
            app._draw()
            snapshot("watch_cloud")
            app._snooze_active_alert()
            with closing(sqlite3.connect(app.database_path)) as db, db:
                due_at, status = db.execute("SELECT due_at,status FROM personal_reminders WHERE reminder_id=?", (reminder_id,)).fetchone()
            check("Personal snooze stays scheduled", status == "scheduled" and datetime.fromisoformat(due_at) > now + timedelta(minutes=9))
            check("Deferred water offer resumes", app.prompt_visible)
            app.answer_not_yet()
            app._show_general_alert("Meeting at 1 PM", "Your reminder", "personal", reminder_id)
            app._complete_active_alert()
            with closing(sqlite3.connect(app.database_path)) as db, db:
                status = db.execute("SELECT status FROM personal_reminders WHERE reminder_id=?", (reminder_id,)).fetchone()[0]
            check("Personal reminder completes", status == "done")

            clear_action()
            app.show_history()
            app.root.update()
            check("Panda Home opens", app.history_window.winfo_exists())
            nav = app.nav_page
            first_nav = nav.body.winfo_children()[0]
            report['navigation_layout'] = {
                'canvas': nav.canvas.winfo_geometry(), 'body': nav.body.winfo_geometry(),
                'view': list(nav.canvas.yview()), 'first_button': first_nav.winfo_geometry(),
                'first_button_y': first_nav.winfo_rooty(), 'canvas_y': nav.canvas.winfo_rooty(),
            }
            check("Navigation first button mapped", first_nav.winfo_ismapped())
            check("Navigation starts inside its viewport", nav.canvas.winfo_rooty() <= first_nav.winfo_rooty()
                  < nav.canvas.winfo_rooty() + nav.canvas.winfo_height())
            snapshot("panda_home", app.history_window)
            check("Panda does not cover Panda Home", not app.root.winfo_viewable())
            for index, name in enumerate(("home", "history", "reminders", "settings", "activities", "behaviour", "themes")):
                app.studio_notebook.select(index)
                app.root.update_idletasks()
                snapshot(f"page_{name}", app.history_window)
                check(f"Panda Home navigation: {name}", True)
            original_geometry=app.history_window.geometry()
            app.history_window.geometry("660x440+30+30")
            app.root.update()
            for index,name in enumerate(("home","history","reminders","settings","activities","behaviour","themes")):
                app.studio_notebook.select(index)
                page=app.home_pages[index]
                app.root.update_idletasks()
                page.canvas.yview_moveto(0)
                controls=page.body.winfo_children()
                target=controls[-1] if controls else page.canvas
                if name=="home":
                    snapshot("compact_home_top",app.history_window)
                    check("Narrow quick actions fit",all(b.winfo_ismapped() and
                        b.winfo_rootx()+b.winfo_width()<=page.canvas.winfo_rootx()+page.canvas.winfo_width()
                        for b in app.sip_buttons))
                before=page.canvas.yview()[0]
                for _ in range(20):target.event_generate("<MouseWheel>",delta=-120)
                app.root.update_idletasks()
                overflowing=page.body.winfo_reqheight()>page.canvas.winfo_height()
                check(f"Small Home wheel routes over controls: {name}",not overflowing or page.canvas.yview()[0]>before)
                snapshot(f"small_page_{name}",app.history_window)
                check(f"Small Home content viewport stays inside window: {name}",page.canvas.winfo_rootx()>=app.history_window.winfo_rootx() and page.canvas.winfo_rootx()+page.canvas.winfo_width()<=app.history_window.winfo_rootx()+app.history_window.winfo_width())
                if name in ("home", "history"):
                    check(f"Narrow Home table fits viewport: {name}", not page.horizontal.winfo_ismapped())
            app.history_window.geometry(original_geometry)
            app.root.update_idletasks()
            app.behavior_canvas.yview_moveto(1)
            app.root.update_idletasks()
            snapshot("behaviour_bottom", app.history_window)
            check("Behaviour scroll reaches the bottom", app.behavior_canvas.yview()[1] > 0.99)
            entry_module = __import__(pet_type.__module__)
            picker = entry_module.filedialog.asksaveasfilename
            csv_path = Path(data_dir)/"export.csv"
            entry_module.filedialog.asksaveasfilename = lambda **kwargs: str(csv_path)
            try:
                app.export_history()
            finally:
                entry_module.filedialog.asksaveasfilename = picker
            check("CSV export contains recorded intake", csv_path.exists() and "200" in csv_path.read_text(encoding="utf-8-sig"))
            app.undo_latest_entry()
            with closing(sqlite3.connect(app.database_path)) as db:
                count = db.execute("SELECT COUNT(*) FROM water_entries").fetchone()[0]
            check("Undo requires inline confirmation", count == 1 and app.undo_confirmation_id is not None)
            app.undo_latest_entry()
            with closing(sqlite3.connect(app.database_path)) as db:
                count = db.execute("SELECT COUNT(*) FROM water_entries").fetchone()[0]
            check("Confirmed undo removes exactly the latest entry", count == 0)
            app._hide_studio()
            app.reminder_title_var.set("")
            app.add_personal_reminder()
            check("Reminder validation is inline", bool(app.reminder_feedback_var.get()))

            from_module = __import__(pet_type.__module__)
            # Frozen entry-point classes belong to __main__; the catalog remains there.
            catalog = getattr(from_module, "ACTIVITY_LABELS")
            for key in catalog:
                clear_action()
                app._play_activity(key)
                app._draw()
                app.root.update_idletasks()
                check(f"Activity dispatch and render: {key}", True)

            for theme in ("classic","spooky","diwali"):
                clear_action();app.theme_mode.set(theme)
                app.show_history();app.studio_notebook.select(4)
                mirror_button=next(button for button in app.activity_buttons if button.cget("text")=="Mirror surprise")
                mirror_button.invoke()
                until=time.monotonic()+.2
                while time.monotonic()<until:app.root.update()
                check(f"Actual mirror activity button launches: {theme}",app.idle_mood=="mirror_surprise")
                for index,elapsed in enumerate((.3,1.3,2.5,3.3,4.0,5.0,6.2,7.8)):
                    app.idle_mood_started_at=datetime.now()-timedelta(seconds=elapsed)
                    app._draw();app.root.update_idletasks()
                    check(f"Mirror pose renders with persistent theme: {theme}:{index}",bool(app.canvas.find_withtag("mirror_body")))
                    snapshot(f"mirror_{theme}_{index}")
            clear_action();app.theme_mode.set("spooky")
            app.pranks_enabled.set(False)
            app._play_activity("boo",automatic=True)
            check("Disabled automatic pranks do not launch",not app.idle_mood)
            app.show_history();app.studio_notebook.select(4)
            next(button for button in app.activity_buttons if button.cget("text")=="Boo prank").invoke()
            until=time.monotonic()+.2
            while time.monotonic()<until:app.root.update()
            check("Actual Boo button works with auto pranks off",app.idle_mood=="boo_prank")
            for index,elapsed in enumerate((.2,.8,1.8,3.7)):
                app.idle_mood_started_at=datetime.now()-timedelta(seconds=elapsed)
                app._draw();snapshot(f"boo_phase_{index}")
                check(f"Boo phase draws cloud and dressed pet: {index}",bool(app.canvas.find_withtag("boo_body")) and bool(app.canvas.find_withtag("cloud")))
            app.show_prompt()
            check("Water reminder interrupts prank",app.prompt_visible and not app.idle_mood)
            clear_action()
            for index in range(8):
                app.idle_mood="theme:spooky";app.idle_mood_until=datetime.now()+timedelta(minutes=1)
                elapsed=sum(seconds for _,seconds in app.scene_manifest["spooky"]["timeline"][:index])
                app.canvas.delete("all");app._draw_scene("spooky",elapsed)
                check(f"Ghost seasonal scene stays dressed: {index}",bool(app.canvas.find_withtag("scene_spooky")))
            clear_action()

            # Exercise the actual Home buttons, not merely the scene helper.
            automatic_scenes = app.theme_activity_enabled.get()
            app.theme_activity_enabled.set(False)
            for theme in from_module.PROP_KEYS:
                clear_action()
                old_theme = app._current_theme()
                app.home_pages[4].canvas.yview_moveto(1)
                app.theme_mode.set(theme)
                app.show_history()
                app.studio_notebook.select(4)
                app.root.update()
                check(f"Theme switch reveals new activity controls: {theme}", old_theme == theme or app.home_pages[4].canvas.yview()[0] == 0)
                app.home_pages[4].canvas.yview_moveto(0)
                expected = from_module.theme_activity_options(theme, app.scene_manifest, True)
                check(f"Theme activity entries update: {theme}",
                      tuple(app.theme_activity_buttons) == tuple(item[0] for item in expected)
                      and app.theme_activity_buttons["scene"].cget("text") == app.scene_manifest[theme]["title"])
                snapshot(f"activities_theme_{theme}", app.history_window)
                app.theme_activity_buttons["scene"].invoke()
                deadline = time.monotonic()+.20
                while time.monotonic()<deadline:
                    app.root.update(); time.sleep(.01)
                check(f"Home button launches themed scene: {theme}", app.idle_mood == "theme:"+theme)
                check(f"Home hides for themed performance: {theme}", not app.history_window.winfo_viewable() and app.root.winfo_viewable())
                if theme in from_module.THEME_EFFECT_LABELS:
                    clear_action()
                    app.show_history(); app.studio_notebook.select(4); app.root.update()
                    app.theme_activity_buttons["effect"].invoke()
                    deadline = time.monotonic()+.20
                    while time.monotonic()<deadline:
                        app.root.update(); time.sleep(.01)
                    check(f"Home button launches distinct effect: {theme}", app.desktop_effects.window is not None and app.idle_mood.startswith("pack:"))
            clear_action()
            app.theme_mode.set("holi")
            app.theme_effects_enabled.set(False)
            app.show_history(); app.studio_notebook.select(4); app._refresh_theme_activities()
            check("Disabled effects visible but disabled in Activities", app.theme_activity_buttons["effect"].instate(["disabled"]) and not app.theme_activity_buttons["scene"].instate(["disabled"]))
            app.prompt_visible=True
            app._refresh_theme_activities()
            check("Activities respect active reminders", all(button.instate(["disabled"]) for button in (*app.theme_activity_buttons.values(), *app.activity_buttons)))
            app.prompt_visible=False; app.theme_effects_enabled.set(True)
            app.theme_mode.set("classic"); app._refresh_theme_activities()
            check("Classic has no fake themed activities", not app.theme_activity_buttons and app.theme_preview_button.instate(["disabled"]))
            app.theme_mode.set("Auto"); app._refresh_theme_activities()
            resolved = app._current_theme()
            check("Auto activities match resolved calendar theme", bool(app.theme_activity_buttons) == (resolved != "classic"))
            app.theme_activity_enabled.set(automatic_scenes)
            app._hide_studio()
            clear_action()
            left, top, right, bottom = app._screen_bounds()
            app.pet_x = float(left+20)
            app.pet_y = float(top+100)
            app._move_root(round(app.pet_x), round(app.pet_y))
            app.cursor_mode.set("Follow")
            # Keep runner inactivity from scheduling a yawn while testing pointer motion.
            app.user_was_inactive = False
            app.inactivity_yawn_shown = False
            app.system_idle_seconds_cache = 0
            app.last_system_idle_check = datetime.now()
            point = (min(right-20, left+900), min(bottom-20, top+650))
            ctypes.windll.user32.SetCursorPos(*point)
            app.root.update()
            app._close_chatter_card()
            app.idle_mood = ""
            app.motion_mode = "idle"
            check("Windows pointer was positioned", app.root.winfo_pointerxy() == point)
            before = math.hypot(point[0]-app.pet_x-90, point[1]-app.pet_y-92)
            app._check_cursor_reaction(datetime.now())
            after = math.hypot(point[0]-app.pet_x-90, point[1]-app.pet_y-92)
            check("Live Windows pointer follow moves closer", after < before)
            app._draw()
            snapshot("walk")
            app._mouse_enter(None)
            check("Hover does not interrupt live follow", not app.chatter_until)
            clear_action()
            app.cursor_mode.set("Avoid")
            app.pet_x = float(left + (right-left-180)//2)
            app.pet_y = float(top+100)
            app._move_root(round(app.pet_x), round(app.pet_y))
            lane = app.pet_y
            pointer = (round(app.pet_x+90), round(app.pet_y+75))
            ctypes.windll.user32.SetCursorPos(*pointer)
            app.root.update()
            app.next_cursor_reaction = datetime.min
            app._check_cursor_reaction(datetime.now())
            before_escape = app.pet_x
            for _ in range(12): app._update_roaming(datetime.now())
            check("Live cursor avoidance moves away from aligned pointer", abs(app.pet_x-before_escape)>1)
            check("Cursor avoidance stays on horizontal lane", app.pet_y == lane)
            app._mouse_enter(None)
            check("Hover does not interrupt avoidance", not app.chatter_until)
            snapshot("cursor_avoid")
            clear_action()
            app.cursor_mode.set("Follow")
            app.pet_x = float(left+20)
            app._move_root(round(app.pet_x), round(app.pet_y))
            ctypes.windll.user32.SetCursorPos(*point)
            app._check_cursor_reaction(datetime.now())
            app._show_chatter("A deliberate pause", seconds=3)
            check("Deliberate chatter pauses locomotion", app._locomotion_paused())
            position = (app.pet_x, app.pet_y)
            app._check_cursor_reaction(datetime.now())
            check("Hover cloud holds pointer-follow position", position == (app.pet_x, app.pet_y))
            app._draw()
            check("Paused locomotion resets walk phase", app.gait_signature is None)
            snapshot("hover_standing")
            app.chatter_until = None
            app.chatter_text = ""
            app._close_chatter_card()
            app._check_cursor_reaction(datetime.now())
            check("Follow resumes after hover cloud closes", position != (app.pet_x, app.pet_y))
            app._draw()
            for name, point, target in (
                ("top_left",(left,top),(left,top+100)),
                ("bottom_right",(right-1,bottom-1),(right-180,top+100)),
            ):
                ctypes.windll.user32.SetCursorPos(*point)
                for _ in range(2000):
                    app._check_cursor_reaction(datetime.now())
                    if app.cursor_at_rest:
                        break
                app.root.update_idletasks()
                check(f"Follow reaches physical screen edge: {name}",
                      abs(app.pet_x-target[0])<1 and abs(app.pet_y-target[1])<1)
                check(f"Pet canvas stays visible at edge: {name}",
                      left<=app.pet_x<=right-180 and top<=app.pet_y<=bottom-184)
                app._draw()
                snapshot(f"edge_{name}")

            clear_action()
            for name, position in (
                ("top_left", (left, top)), ("top_right", (right-180, top)),
                ("bottom_left", (left, bottom-184)), ("bottom_right", (right-180, bottom-184)),
            ):
                app._move_root(*position)
                app.root.update_idletasks()
                app.show_prompt()
                app._draw()
                check(f"Water cloud preserves pet at {name}", (app.pet_x, app.pet_y) == position)
                cloud_bounds = app.canvas.bbox("cloud")
                check(f"Water cloud visible at {name}", cloud_bounds and cloud_bounds[0]>=0 and cloud_bounds[1]>=0 and cloud_bounds[2]<=app.width and cloud_bounds[3]<=app.height)
                positions = [app.canvas.bbox(app.canvas.find_withtag(tag)[1])[0] for tag in ("amount_100", "amount_200", "amount_300")]
                check(f"Water amounts retain reading order at {name}", positions == sorted(positions))
                snapshot(f"water_edge_{name}")
                app.snooze_water()
                app._close_chatter_card()
                app.root.update_idletasks()
                check(f"Closing cloud preserves pet at {name}", (app.pet_x, app.pet_y) == position)


            clear_action()
            app.hungry = True
            app.hunger_requested = True
            app.feed_panda()
            check("Bamboo feeding clears hunger", not app.hungry and app.idle_mood == "feed")
            app._draw()
            snapshot("feed")
            clear_action()
            app.theme_mode.set("diwali")
            app._draw()
            check("Full-body themed idle replaces sticker", len(app.canvas.find_withtag("season_body")) == 1)
            snapshot("theme_diwali_idle")
            app.show_prompt()
            app._draw()
            check("Seasonal outfit remains during water offer", bool(app.canvas.find_withtag("outfit_diwali")))
            check("Festival tint reaches water cloud", any(app.canvas.itemcget(i,"fill") == "#FFF2D9" for i in app.canvas.find_withtag("cloud") if app.canvas.type(i)=="polygon"))
            snapshot("theme_diwali_water")
            app.answer_not_yet()
            clear_action()
            for key in from_module.PROP_KEYS:
                app.theme_mode.set(key)
                app._draw()
                check(f"Full-body theme loaded: {key}", bool(app.canvas.find_withtag("season_body")))
            for theme in ("diwali","spooky","holi","christmas","winter"):
                app.theme_mode.set(theme)
                for key in ("walk","run","water_offer","bow","sleep","eat_bamboo","hula_hoop","watch"):
                    image=app._pack_image(key,index=0)
                    raw=app.images["panda"][f"pack_{key}_0"]
                    check(f"Persistent outfit: {theme}:{key}",str(image)!=str(raw))
                clear_action()
                app.theme_mode.set(theme)
                app.motion_mode="escaping"
                app.walk_direction="right"
                app._draw();snapshot(f"outfit_{theme}_running")
                app.motion_mode="walking"
                app.pending_edge_action="bored_edge"
                app.bored_walk_started=time.monotonic()
                app._draw()
                raw_bored={str(app.images["panda"][f"pack_bored_shuffle_{i}"]) for i in range(app.pack_manifest["bored_shuffle"]["frames"])}
                drawn=[app.canvas.itemcget(i,"image") for i in app.canvas.find_all() if app.canvas.type(i)=="image"]
                check(f"Persistent outfit during bored walk: {theme}",bool(drawn) and not any(i in raw_bored for i in drawn))
            clear_action()
            app.theme_mode.set("diwali")
            app._play_theme_scene("diwali")
            app.root.update()
            check("Diwali desktop effects start",app.desktop_effects.window is not None)
            effect_window=app.desktop_effects.window
            hwnd=ctypes.windll.user32.GetAncestor(effect_window.winfo_id(),2)
            get_style=getattr(ctypes.windll.user32,"GetWindowLongPtrW",ctypes.windll.user32.GetWindowLongW)
            style=get_style(hwnd,-20)
            check("Desktop effects are click-through and nonactivating",bool(style & 0x20) and bool(style & 0x08000000))
            snapshot("diwali_desktop_fireworks",effect_window)
            app.show_prompt()
            check("Water cancels desktop effects",app.desktop_effects.window is None)
            clear_action()
            # Verify every exported pose through the packaged renderer, then
            # capture a sheet of actual Windows output for each scene.
            app.theme_mode.set("classic")
            for key,metadata in app.scene_manifest.items():
                clear_action()
                scene_width=360 if key=="peekaboo" else 180
                app._resize_anchored(scene_width,184)
                contact=Image.new("RGB",(scene_width*4,368),"#f4eadd")
                seen=set();elapsed=0
                for index,seconds in metadata["timeline"]:
                    if index not in seen:
                        seen.add(index)
                        app.idle_mood="log_play" if key=="log" else "meditate" if key=="meditate" else "peekaboo_pillar" if key=="peekaboo" else "theme:"+key
                        app.idle_mood_until=datetime.now()+timedelta(minutes=1)
                        app.idle_mood_started_at=datetime.now()-timedelta(seconds=elapsed+seconds/2)
                        app._draw();app.root.update_idletasks()
                        body=app.canvas.find_withtag("scene_body")
                        check(f"Packaged scene pose: {key}:{index}",len(body)==1 and app.canvas.itemcget(body[0],"image")==str(app.scene_images[key][index]))
                        check(f"Scene canvas bounds: {key}:{index}",app.canvas.bbox(body[0])==(0,4,scene_width,184))
                        ctypes.windll.dwmapi.DwmFlush()
                        shot=ImageGrab.grab(bbox=(app.root.winfo_rootx(),app.root.winfo_rooty(),app.root.winfo_rootx()+scene_width,app.root.winfo_rooty()+184),all_screens=True)
                        contact.paste(shot,((index%4)*scene_width,(index//4)*184))
                    elapsed+=seconds
                filename=f"scene_{key}_all_poses.png";contact.save(output_path/filename)
                report["screenshots"].append(filename)
            clear_action()
            for direction in ("left","right"):
                contact=Image.new("RGB",(720,368),"#f4eadd")
                for index in range(8):
                    app.canvas.delete("all")
                    expected=app._image(f"walk_{direction}_{index+1}")
                    app.canvas.create_image(90,94,image=expected)
                    app.root.update_idletasks();ctypes.windll.dwmapi.DwmFlush()
                    shot=ImageGrab.grab(bbox=(app.root.winfo_rootx(),app.root.winfo_rooty(),app.root.winfo_rootx()+180,app.root.winfo_rooty()+184),all_screens=True)
                    contact.paste(shot,((index%4)*180,(index//4)*184))
                    check(f"Packaged gait frame: {direction}:{index}",True)
                filename=f"walk_{direction}_all_poses.png";contact.save(output_path/filename);report["screenshots"].append(filename)
            clear_action()
            app.theme_mode.set("spooky")
            for action in ("walk", "walk_left", "run", "run_left", "bow", "sleep", "eat_bamboo", "hula_hoop", "water_offer"):
                if action in ("walk", "walk_left", "run", "run_left"):
                    base = action.split("_")[0]
                    direction = "left" if action.endswith("_left") else "right"
                    image = app._image(f"{base}_{direction}_1")
                else:
                    image = app._pack_image(action, index=0)
                check(f"Continuous ghost cloak packaged: {action}", str(image) != str(app.images["panda"][f"pack_{action}_0"]))
                app.canvas.delete("all")
                app.canvas.create_image(90,94,image=image)
                # Flush paint without processing the live pet's timer, which
                # could replace this specific frame with an idle frame.
                app.root.update_idletasks();ctypes.windll.dwmapi.DwmFlush()
                filename=f"ghost_cloak_{action}.png"
                shot=ImageGrab.grab(bbox=(app.root.winfo_rootx(),app.root.winfo_rooty(),app.root.winfo_rootx()+180,app.root.winfo_rooty()+184),all_screens=True)
                shot.save(output_path/filename);report["screenshots"].append(filename)
            clear_action()
            app.theme_mode.set("spooky")
            app._play_theme_scene("spooky")
            check("Ghost scene launches as own animation",app.idle_mood=="theme:spooky")
            app.show_prompt()
            check("Water interrupts seasonal play cleanly",app.prompt_visible and not app.idle_mood)
            app.answer_not_yet()
            app.sad_until=datetime.now()-timedelta(seconds=1)
            app._tick()
            check("Not yet returns to normal from seasonal context",app.state=="normal" and not app.prompt_visible)
            clear_action()
            app.theme_mode.set("shiva")
            app.next_theme_activity=datetime.now()-timedelta(seconds=1)
            app._check_theme_activity(datetime.now())
            check("Shivaratri uses its meditation and damru scene", app.idle_mood=="theme:shiva")
            app.theme_mode.set("Auto")
            app.birthday.set("10-09")
            app._save_settings()
            stored=json.loads(app.settings_path.read_text())
            check("Festival and birthday settings persist", stored["theme_mode"]=="Auto" and stored["birthday"]=="10-09")
            check("Settings persist in isolated data", app.settings_path.exists())
            clear_action()
            app.show_history()
            app.studio_notebook.select(0)
            app.home_pages[0].canvas.yview_moveto(0)
            app.root.update()
            check("Empty history renders first sip guidance", app.empty_label.winfo_ismapped() and app._today_total()==0)
            snapshot("empty_home",app.history_window)
            with closing(sqlite3.connect(app.database_path)) as db, db:
                for i,ml in enumerate((1550,1800,1300,2000,1100,1850),1):
                    stamp=(datetime.now()-timedelta(days=7-i)).replace(hour=12,minute=0)
                    db.execute("INSERT INTO water_entries (recorded_at,millilitres) VALUES (?,?)",(stamp.isoformat(),ml))
                for i in (4,3,2,1):
                    stamp=datetime.now()-timedelta(minutes=i*15)
                    if stamp.date()==datetime.now().date():
                        db.execute("INSERT INTO water_entries (recorded_at,millilitres) VALUES (?,?)",(stamp.isoformat(),250))
            app._refresh_history()
            for button,amount in zip(app.sip_buttons,(100,200,300)):
                before=app._today_total()
                count=len(app.sip_log.get_children())
                button.invoke()
                app.root.update()
                check(f"Home +{amount} adds exactly one entry",app._today_total()==before+amount and
                      len(app.sip_log.get_children())==count+1 and app.today_total_cache==before+amount)
            check("Home shows just the latest three entries",len(app.entry_tree.get_children())==3)
            check("Empty history guidance clears after logging",not app.empty_label.winfo_ismapped())
            for i,t in enumerate((.1,.62,1.2,2.35)):
                app.companion_card.start=time.monotonic()-t
                app.companion_card.redraw()
                snapshot(f"quick_log_{i}",app.history_window)
            app.companion_card.expires=0
            app.companion_card.start=None
            app.companion_card.redraw()
            snapshot("sample_week",app.history_window)
            app._hide_studio()
            clear_action()
            from wardrobe import BRIMS
            # Render the same fitted, compressed frames loaded by the installed
            # application on a plain background so gaps remain easy to see.
            for theme in (*BRIMS, "spooky"):
                contact=Image.new("RGB",(6*180,3*180),"#F6F8F4")
                bases=list(app.grove.faces)
                sprites=[app.grove.dressed(app,i,theme) for i in range(6)]
                for family in ("walk","walk_left","run","run_left"):
                    for i in (0,3,6):
                        key=f"pack_{family}_{i}"
                        bases.append(app.image_pil[key])
                        sprites.append(app.wardrobe.dress(app.image_pil[key],theme,key))
                for i,frame in enumerate(sprites):
                    contact.paste(frame,(i%6*180,i//6*180),frame)
                    check(f"Fitted accessory visible {theme} pose {i}",frame.crop((0,0,180,65)).tobytes()!=bases[i].crop((0,0,180,65)).tobytes())
                filename="fit_"+theme+".png"
                contact.save(output_path/filename)
                report["screenshots"].append(filename)
            report["passed"] = True
            app.close()
            app = None
    except Exception:
        report["error"] = traceback.format_exc()
    finally:
        if app is not None:
            try:
                app.close()
            except Exception:
                pass
        if previous_data is None:
            os.environ.pop("WATER_PANDA_DATA_DIR", None)
        else:
            os.environ["WATER_PANDA_DATA_DIR"] = previous_data
        (output_path / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if not report["passed"]:
        raise SystemExit(1)
