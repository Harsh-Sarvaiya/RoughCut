"""Native drop window. Video processing runs on a worker; only Tk's thread updates widgets."""
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import subprocess
import sys
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from tkinterdnd2 import COPY, DND_FILES, REFUSE_DROP, TkinterDnD

from .pipeline import ROOT, VIDEO_TYPES, edit_clips


def open_video(path: Path) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"The exported video has moved:\n{path}")
    if os.name == "nt":
        os.startfile(str(path))
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


class DropWindow:
    def __init__(self, root, output=ROOT / "output", cache=ROOT / ".models"):
        self.root, self.output, self.cache = root, output, cache
        self.clips: list[Path] = []
        self.video: Path | None = None
        self.busy = self.close_after_export = False
        self.events = SimpleQueue()
        root.title("RoughCut")
        root.minsize(340, 260)
        root.geometry("480x320")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        body = ttk.Frame(root, padding=16)
        body.grid(sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        self.drop = ttk.Button(body, text="Drop clips here\nor click to choose MP4 and MOV files",
                               padding=(12, 18), command=self.browse)
        self.drop.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.files = ttk.Treeview(body, show="tree", height=4, selectmode="none")
        self.files.column("#0", width=200, minwidth=50)
        self.files.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(8, 0))
        self.status = ttk.Label(body, text="Choose clips to start.", wraplength=390)
        self.status.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 4))
        body.bind("<Configure>", lambda e: self.status.configure(wraplength=max(180, e.width - 36)))
        self.bar = ttk.Progressbar(body, mode="indeterminate")
        self.bar.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        self.bar.grid_remove()
        self.clear = ttk.Button(body, text="Clear", command=self.reset, state="disabled")
        self.clear.grid(row=4, column=0, sticky="w")
        self.action = ttk.Button(body, text="Go", width=12, command=self.primary, state="disabled")
        self.action.grid(row=4, column=1, sticky="e")
        self.can_drop = True
        try:
            TkinterDnD.require(root)
            for widget in (body, self.drop, self.files):
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<DropEnter>>", self.drop_action)
                widget.dnd_bind("<<DropPosition>>", self.drop_action)
                widget.dnd_bind("<<Drop>>", self.on_drop)
        except (tk.TclError, RuntimeError):
            self.can_drop = False
            self.drop.configure(text="Choose MP4 and MOV files")
            self.status.configure(text="Drag and drop is unavailable here. Click above to choose clips.")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.drop.focus_set()

    def drop_action(self, event):
        return REFUSE_DROP if self.busy else COPY

    def on_drop(self, event):
        if self.busy:
            return REFUSE_DROP
        return COPY if self.add(self.root.tk.splitlist(event.data)) else REFUSE_DROP

    def browse(self):
        if self.busy:
            return
        paths = filedialog.askopenfilenames(parent=self.root, title="Choose clips",
            filetypes=[("Video clips", "*.mp4 *.mov *.MP4 *.MOV")])
        if paths:
            self.add(paths)

    def add(self, paths):
        valid, skipped = [], 0
        for name in paths:
            try:
                path = Path(name).resolve()
                if path.is_file() and path.suffix.lower() in VIDEO_TYPES:
                    valid.append(path)
                    continue
            except (OSError, RuntimeError, ValueError):
                pass
            skipped += 1
        if valid:
            if self.video is not None:
                self.reset()
            self.clips = list(dict.fromkeys([*self.clips, *valid]))
            self.files.delete(*self.files.get_children())
            for path in self.clips:
                self.files.insert("", "end", text=path.name, values=(str(path),))
            self.action.configure(text="Go", state="normal")
            self.clear.configure(state="normal")
        count = len(self.clips)
        status = f"{count} clip{'s' if count != 1 else ''} selected."
        if skipped:
            status += f" Skipped {skipped}. Choose MP4 or MOV files."
        self.status.configure(text=status)
        return bool(valid)

    def reset(self):
        self.clips.clear()
        self.video = None
        self.files.delete(*self.files.get_children())
        self.status.configure(text="Choose clips to start.")
        self.action.configure(text="Go", state="disabled")
        self.clear.configure(state="disabled")

    def primary(self):
        if self.busy or not self.clips:
            return
        if self.video is not None:
            try:
                open_video(self.video)
            except OSError as exc:
                messagebox.showerror("Could not open the video", str(exc), parent=self.root)
            return
        self.busy = True
        for button in (self.drop, self.clear, self.action):
            button.configure(state="disabled")
        self.status.configure(text="Starting the edit...")
        self.bar.grid()
        self.bar.start()
        Thread(target=self.export, args=(tuple(self.clips),), name="roughcut-export").start()
        self.root.after(100, self.check_export)

    def export(self, clips):
        try:
            warnings = []
            folder = edit_clips(clips, self.output, self.cache, warning=warnings.append,
                                progress=lambda msg: self.events.put(("status", msg)))
            self.events.put(("done", (folder / "finished.mp4", warnings)))
        except Exception as exc:
            self.events.put(("error", str(exc)))

    def check_export(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except Empty:
                self.root.after(100, self.check_export)
                return
            if kind == "status":
                self.status.configure(text=value)
                continue
            self.busy = False
            self.bar.stop()
            self.bar.grid_remove()
            for button in (self.drop, self.clear, self.action):
                button.configure(state="normal")
            if kind == "done":
                self.video, warnings = value
                self.status.configure(text="\n".join(["Video ready", str(self.video), *warnings]))
                self.action.configure(text="Open video")
                if self.close_after_export:
                    self.root.destroy()
            else:
                self.close_after_export = False
                self.root.deiconify()
                self.status.configure(text="Export failed. Your clips are still selected.")
                messagebox.showerror("Export failed", value, parent=self.root)
            return

    def close(self):
        if not self.busy:
            self.root.destroy()
        elif messagebox.askyesno("Finish in the background?",
                f"Close this window and finish saving your video in\n{self.output}?", parent=self.root):
            self.close_after_export = True
            self.root.withdraw()


def main():
    root = tk.Tk()
    DropWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
