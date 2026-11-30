"""Tkinter-based overlay UI for Lock Screen, Teacher Screen Broadcast, and Announcements."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import simpledialog
from typing import Callable

from common.win_capture import image_bytes_to_tk_png


class StudentOverlayManager:
    """Thread-safe GUI manager running on a dedicated Tk thread."""

    def __init__(self, lab_key: str, on_local_unlock: Callable[[], None] | None = None) -> None:
        self.lab_key = lab_key
        self.on_local_unlock = on_local_unlock
        self._queue: queue.Queue[tuple[str, tuple]] = queue.Queue()
        self._started = threading.Event()
        self._thread = threading.Thread(target=self._run_loop, name="StudentOverlayUI", daemon=True)
        self._thread.start()
        self._started.wait(timeout=5.0)

    def _post(self, action: str, *args) -> None:
        self._queue.put((action, args))

    def set_locked(self, locked: bool, message: str = "หน้าจอถูกล็อกโดยครูผู้สอน") -> None:
        self._post("lock", locked, message)

    def start_broadcast(self) -> None:
        self._post("broadcast_start")

    def update_broadcast_frame(self, jpeg_bytes: bytes) -> None:
        # Avoid piling up stale frames if UI thread is busy
        self._post("broadcast_frame", jpeg_bytes)

    def stop_broadcast(self) -> None:
        self._post("broadcast_stop")

    def show_message(self, title: str, message: str, duration: int = 15) -> None:
        self._post("message", title, message, duration)

    def shutdown(self) -> None:
        self._post("quit")

    def _run_loop(self) -> None:
        root = tk.Tk()
        root.withdraw()

        state = {
            "lock_win": None,
            "lock_msg_var": tk.StringVar(value=""),
            "bc_win": None,
            "bc_label": None,
            "bc_photo": None,
            "msg_win": None,
            "screen_w": root.winfo_screenwidth(),
            "screen_h": root.winfo_screenheight(),
        }

        def emergency_unlock(_event=None) -> None:
            entered = simpledialog.askstring(
                "ปลดล็อกฉุกเฉิน",
                "กรอกรหัสห้องปฏิบัติการ (Lab Key) เพื่อปลดล็อก:",
                show="*",
                parent=root,
            )
            if entered is not None and entered == self.lab_key:
                hide_lock()
                stop_bc()
                if self.on_local_unlock:
                    self.on_local_unlock()

        def show_lock(message: str) -> None:
            state["lock_msg_var"].set(message or "หน้าจอถูกล็อกโดยครูผู้สอน")
            win = state["lock_win"]
            if win and win.winfo_exists():
                win.lift()
                win.focus_force()
                return

            win = tk.Toplevel(root)
            win.title("Locked - Smart Lab Control")
            win.configure(bg="#0f172a")
            win.overrideredirect(True)
            win.geometry(f"{state['screen_w']}x{state['screen_h']}+0+0")
            win.attributes("-topmost", True)
            win.protocol("WM_DELETE_WINDOW", lambda: None)
            win.bind("<Control-Alt-Shift-U>", emergency_unlock)
            win.bind("<Control-Alt-Shift-u>", emergency_unlock)

            frame = tk.Frame(win, bg="#0f172a")
            frame.place(relx=0.5, rely=0.5, anchor="center")

            tk.Label(
                frame, text="🔒", font=("Segoe UI Emoji", 56), bg="#0f172a", fg="#38bdf8"
            ).pack(pady=(0, 12))
            tk.Label(
                frame, text="หน้าจอถูกล็อกชั่วคราว", font=("Segoe UI", 28, "bold"),
                bg="#0f172a", fg="#f8fafc"
            ).pack(pady=(0, 10))
            tk.Label(
                frame, textvariable=state["lock_msg_var"], font=("Segoe UI", 16),
                bg="#0f172a", fg="#94a3b8", wraplength=760, justify="center"
            ).pack(pady=(0, 20))
            tk.Label(
                frame, text="กรุณารอคำสั่งจากครูผู้สอน • Smart Lab Control",
                font=("Segoe UI", 11), bg="#0f172a", fg="#475569"
            ).pack()

            win.lift()
            win.focus_force()
            state["lock_win"] = win

        def hide_lock() -> None:
            win = state["lock_win"]
            state["lock_win"] = None
            if win and win.winfo_exists():
                win.destroy()

        def start_bc() -> None:
            win = state["bc_win"]
            if win and win.winfo_exists():
                win.lift()
                return
            win = tk.Toplevel(root)
            win.title("Teacher Screen Broadcast")
            win.configure(bg="#020617")
            win.overrideredirect(True)
            win.geometry(f"{state['screen_w']}x{state['screen_h']}+0+0")
            win.attributes("-topmost", True)
            win.protocol("WM_DELETE_WINDOW", lambda: None)
            win.bind("<Control-Alt-Shift-U>", emergency_unlock)
            win.bind("<Control-Alt-Shift-u>", emergency_unlock)

            banner = tk.Frame(win, bg="#1e293b", height=32)
            banner.pack(fill="x", side="top")
            tk.Label(
                banner,
                text="📺 กำลังถ่ายทอดหน้าจอจากเครื่องครู (Teacher Broadcast)",
                font=("Segoe UI", 10, "bold"),
                bg="#1e293b", fg="#38bdf8", padx=12, pady=5,
            ).pack(side="left")

            lbl = tk.Label(win, bg="#020617")
            lbl.pack(fill="both", expand=True)

            state["bc_win"] = win
            state["bc_label"] = lbl
            win.lift()

        def update_bc(jpeg_bytes: bytes) -> None:
            if not state["bc_win"] or not state["bc_win"].winfo_exists():
                start_bc()
            lbl = state["bc_label"]
            if not lbl:
                return
            try:
                png_bytes = image_bytes_to_tk_png(
                    jpeg_bytes, state["screen_w"], max(100, state["screen_h"] - 32)
                )
                photo = tk.PhotoImage(data=png_bytes)
                lbl.configure(image=photo)
                state["bc_photo"] = photo  # keep reference
            except Exception:
                pass

        def stop_bc() -> None:
            win = state["bc_win"]
            state["bc_win"] = None
            state["bc_label"] = None
            state["bc_photo"] = None
            if win and win.winfo_exists():
                win.destroy()

        def show_msg(title: str, message: str, duration: int) -> None:
            old = state["msg_win"]
            if old and old.winfo_exists():
                old.destroy()

            win = tk.Toplevel(root)
            win.title(title or "ประกาศจากครู")
            win.configure(bg="#1e293b")
            win.attributes("-topmost", True)
            win.resizable(False, False)

            w, h = 460, 230
            x = (state["screen_w"] - w) // 2
            y = max(40, (state["screen_h"] - h) // 3)
            win.geometry(f"{w}x{h}+{x}+{y}")

            tk.Label(
                win, text=f"📢 {title or 'ประกาศจากครูผู้สอน'}",
                font=("Segoe UI", 14, "bold"), bg="#1e293b", fg="#38bdf8",
                anchor="w", padx=18, pady=12
            ).pack(fill="x")

            tk.Label(
                win, text=message, font=("Segoe UI", 12),
                bg="#1e293b", fg="#f1f5f9", wraplength=420,
                justify="left", anchor="nw", padx=18
            ).pack(fill="both", expand=True)

            btn = tk.Button(
                win, text="รับทราบ", font=("Segoe UI", 11, "bold"),
                bg="#0284c7", fg="white", relief="flat", padx=20, pady=6,
                command=win.destroy
            )
            btn.pack(pady=(6, 14))
            state["msg_win"] = win
            win.lift()
            win.focus_force()

            if duration and duration > 0:
                win.after(int(duration) * 1000, lambda: win.destroy() if win.winfo_exists() else None)

        def poll_queue() -> None:
            # Keep only the latest broadcast frame in a burst
            latest_bc_frame = None
            other_actions: list[tuple[str, tuple]] = []

            while True:
                try:
                    action, args = self._queue.get_nowait()
                except queue.Empty:
                    break
                if action == "broadcast_frame":
                    latest_bc_frame = args[0]
                else:
                    other_actions.append((action, args))

            for action, args in other_actions:
                if action == "lock":
                    if args[0]:
                        show_lock(args[1])
                    else:
                        hide_lock()
                elif action == "broadcast_start":
                    start_bc()
                elif action == "broadcast_stop":
                    stop_bc()
                elif action == "message":
                    show_msg(args[0], args[1], args[2])
                elif action == "quit":
                    root.quit()
                    return

            if latest_bc_frame is not None:
                update_bc(latest_bc_frame)

            # Reinforce topmost lock screen
            if state["lock_win"] and state["lock_win"].winfo_exists():
                state["lock_win"].lift()
                state["lock_win"].attributes("-topmost", True)

            root.after(40, poll_queue)

        self._started.set()
        root.after(40, poll_queue)
        root.mainloop()
