"""
BSP -> FBX Converter - GUI

A small Tkinter front-end around blender_bsp_to_fbx.py. Lets you pick:
  - Blender.exe (auto-detected if possible)
  - your JKA GameData/base folder (for stock textures)
  - a source: either an already-extracted .bsp, or a .pk3 (its maps/*.bsp
    entries are listed so you can pick one or more without extracting by
    hand first - the whole pk3 gets extracted to a sibling folder, once)
  - an export folder (optional - defaults to "<mod root>/fbx_export")
  - whether lit surfaces (lamps, screens, ...) should glow on their own

Settings are remembered between runs in %APPDATA%/bsp2fbx/config.json.

This file is bundled into a standalone .exe with PyInstaller; see
BSP2FBX_Converter.spec. blender_bsp_to_fbx.py is shipped alongside it as a
data file and located via _script_dir() below (works both as a plain
script and frozen into the exe).
"""

import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
import zipfile
from tkinter import filedialog, messagebox, ttk

APP_NAME = "bsp2fbx"

# A dark-blue / gold color scheme styled after the Jedi Academy menus.
COLOR_BG = "#050a1a"
COLOR_PANEL = "#0c1630"
COLOR_BORDER = "#2e4a8f"
COLOR_GOLD = "#e8a33d"
COLOR_GOLD_BRIGHT = "#ffc35a"
COLOR_TEXT = "#dce6ff"
COLOR_TEXT_DIM = "#90a0c8"
COLOR_ENTRY_BG = "#101c3c"
COLOR_SELECT = "#1d3a7a"


def _script_dir():
    if getattr(sys, "frozen", False):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


def config_path():
    appdata = os.environ.get("APPDATA", os.path.expanduser("~"))
    folder = os.path.join(appdata, APP_NAME)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "config.json")


def load_config():
    try:
        with open(config_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    try:
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


def addon_installed_for(blender_exe):
    """Check whether SomaZ's "Import id Tech 3 BSP" add-on is installed
    for the Blender version that blender_exe belongs to."""
    m = re.search(r"Blender (\d+\.\d+)", blender_exe)
    if not m:
        return None
    version = m.group(1)
    roaming = os.environ.get("APPDATA", "")
    addon_init = os.path.join(
        roaming, "Blender Foundation", "Blender", version,
        "scripts", "addons", "import_bsp", "__init__.py")
    return os.path.isfile(addon_init)


def find_blender_candidates():
    found = []
    for base in (r"C:\Program Files\Blender Foundation",
                 r"C:\Program Files (x86)\Blender Foundation"):
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base), reverse=True):
            exe = os.path.join(base, name, "blender.exe")
            if os.path.isfile(exe):
                found.append(exe)
    return found


def autodetect_blender():
    candidates = find_blender_candidates()
    with_addon = [c for c in candidates if addon_installed_for(c)]
    if with_addon:
        return with_addon[0]
    return candidates[0] if candidates else ""


def list_bsp_in_pk3(pk3_path):
    with zipfile.ZipFile(pk3_path) as z:
        return sorted(n for n in z.namelist()
                      if n.lower().startswith("maps/") and n.lower().endswith(".bsp"))


def extract_pk3(pk3_path, log):
    stem = os.path.splitext(os.path.basename(pk3_path))[0]
    stem = re.sub(r'[<>:"/\\|?*]', "_", stem)
    dest = os.path.join(os.path.dirname(pk3_path), stem + "_extracted")
    marker = os.path.join(dest, ".extracted_ok")
    if os.path.isfile(marker):
        log(f"'{stem}' was already extracted to {dest}, reusing that folder.")
        return dest
    log(f"Extracting '{os.path.basename(pk3_path)}' to {dest} ...")
    os.makedirs(dest, exist_ok=True)
    with zipfile.ZipFile(pk3_path) as z:
        z.extractall(dest)
    with open(marker, "w") as f:
        f.write("ok")
    log("Extraction done.")
    return dest


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("BSP to FBX Converter")
        self.geometry("780x680")
        self.minsize(660, 560)
        self.configure(background=COLOR_BG)
        self._set_app_icon()

        self.cfg = load_config()
        self.source_mode = tk.StringVar(value=self.cfg.get("source_mode", "bsp"))
        self.blender_path = tk.StringVar(value=self.cfg.get("blender_path") or autodetect_blender())
        self.gamebase_path = tk.StringVar(value=self.cfg.get("gamebase_path", ""))
        self.bsp_path = tk.StringVar(value=self.cfg.get("bsp_path", ""))
        self.pk3_path = tk.StringVar(value=self.cfg.get("pk3_path", ""))
        self.export_path = tk.StringVar(value=self.cfg.get("export_path", ""))
        self.enable_glow = tk.BooleanVar(value=self.cfg.get("enable_glow", True))

        self.pk3_bsp_entries = []
        self.extracted_pk3_dir = None
        self.work_queue = queue.Queue()
        self.busy = False

        self._setup_style()
        self._build_ui()
        self._on_source_mode_change()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll_log_queue)

    def _set_app_icon(self):
        try:
            self.iconbitmap(os.path.join(_script_dir(), "app_icon.ico"))
        except Exception:
            pass

    # --------------------------------------------------------- styling
    def _setup_style(self):
        style = ttk.Style(self)
        style.theme_use("clam")

        style.configure(".", background=COLOR_BG, foreground=COLOR_TEXT,
                         fieldbackground=COLOR_ENTRY_BG, borderwidth=1)
        style.configure("TFrame", background=COLOR_BG)
        style.configure("TLabel", background=COLOR_BG, foreground=COLOR_TEXT)
        style.configure("Header.TLabel", background=COLOR_BG,
                         foreground=COLOR_GOLD_BRIGHT, font=("Segoe UI", 20, "bold"))
        style.configure("SubHeader.TLabel", background=COLOR_BG,
                         foreground=COLOR_TEXT_DIM, font=("Segoe UI", 9))
        style.configure("TLabelframe", background=COLOR_BG, foreground=COLOR_GOLD,
                         bordercolor=COLOR_BORDER, relief="solid", borderwidth=1)
        style.configure("TLabelframe.Label", background=COLOR_BG,
                         foreground=COLOR_GOLD, font=("Segoe UI", 10, "bold"))
        style.configure("TEntry", fieldbackground=COLOR_ENTRY_BG,
                         foreground=COLOR_TEXT, insertcolor=COLOR_TEXT,
                         bordercolor=COLOR_BORDER)
        style.configure("TButton", background=COLOR_PANEL, foreground=COLOR_GOLD,
                         bordercolor=COLOR_BORDER, focusthickness=0,
                         font=("Segoe UI", 9, "bold"), padding=5)
        style.map("TButton",
                  background=[("active", COLOR_SELECT), ("disabled", COLOR_PANEL)],
                  foreground=[("disabled", COLOR_TEXT_DIM)])
        style.configure("TRadiobutton", background=COLOR_BG, foreground=COLOR_TEXT,
                         font=("Segoe UI", 9))
        style.map("TRadiobutton", background=[("active", COLOR_BG)])
        style.configure("TCheckbutton", background=COLOR_BG, foreground=COLOR_TEXT,
                         font=("Segoe UI", 9))
        style.map("TCheckbutton", background=[("active", COLOR_BG)])
        style.configure("Vertical.TScrollbar", background=COLOR_PANEL,
                         troughcolor=COLOR_BG, bordercolor=COLOR_BORDER,
                         arrowcolor=COLOR_GOLD)
        style.configure("TSeparator", background=COLOR_BORDER)

    # ---------------------------------------------------------- UI build
    def _build_ui(self):
        pad = {"padx": 10, "pady": 4}

        header = tk.Frame(self, background=COLOR_BG)
        header.pack(fill="x", pady=(14, 4))
        tk.Label(header, text="B S P   T O   F B X   C O N V E R T E R",
                 background=COLOR_BG, foreground=COLOR_GOLD_BRIGHT,
                 font=("Segoe UI", 20, "bold")).pack()
        tk.Label(header, text="Jedi Academy map converter",
                 background=COLOR_BG, foreground=COLOR_TEXT_DIM,
                 font=("Segoe UI", 9)).pack()
        rule = tk.Frame(self, background=COLOR_GOLD, height=2)
        rule.pack(fill="x", padx=10, pady=(6, 8))

        top = ttk.Frame(self)
        top.pack(fill="x", **pad)

        self._path_row(top, "Blender.exe:", self.blender_path,
                        self._browse_blender)
        self._path_row(top, "JKA GameData/base folder (for stock textures):",
                        self.gamebase_path, self._browse_gamebase, is_dir=True)

        src = ttk.LabelFrame(self, text="Source")
        src.pack(fill="x", **pad)

        mode_row = ttk.Frame(src)
        mode_row.pack(fill="x", padx=8, pady=(6, 2))
        ttk.Radiobutton(mode_row, text="Pick .bsp file (already extracted)",
                         variable=self.source_mode, value="bsp",
                         command=self._on_source_mode_change).pack(side="left")
        ttk.Radiobutton(mode_row, text="Pick .pk3 file",
                         variable=self.source_mode, value="pk3",
                         command=self._on_source_mode_change).pack(side="left", padx=(16, 0))

        self.bsp_row = ttk.Frame(src)
        self.bsp_row.pack(fill="x", padx=8, pady=2)
        self._path_row(self.bsp_row, ".bsp file:", self.bsp_path,
                        self._browse_bsp, pack_only=True)

        self.pk3_row = ttk.Frame(src)
        self.pk3_row.pack(fill="x", padx=8, pady=2)
        self._path_row(self.pk3_row, ".pk3 file:", self.pk3_path,
                        self._browse_pk3, pack_only=True)

        self.pk3_list_frame = ttk.Frame(src)
        self.pk3_list_frame.pack(fill="both", expand=False, padx=8, pady=(2, 8))
        ttk.Label(self.pk3_list_frame,
                  text="Maps found in this .pk3 (pick one or more):").pack(anchor="w")
        list_holder = ttk.Frame(self.pk3_list_frame)
        list_holder.pack(fill="both", expand=True)
        self.pk3_listbox = tk.Listbox(
            list_holder, selectmode="extended", height=6,
            background=COLOR_ENTRY_BG, foreground=COLOR_TEXT,
            selectbackground=COLOR_SELECT, selectforeground=COLOR_GOLD_BRIGHT,
            highlightbackground=COLOR_BG, highlightcolor=COLOR_BORDER,
            relief="flat", borderwidth=1)
        scrollbar = ttk.Scrollbar(list_holder, orient="vertical",
                                   command=self.pk3_listbox.yview)
        self.pk3_listbox.configure(yscrollcommand=scrollbar.set)
        self.pk3_listbox.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        out = ttk.Frame(self)
        out.pack(fill="x", **pad)
        self._path_row(out, "Export to (empty = next to the map):",
                        self.export_path, self._browse_export, is_dir=True)

        glow_row = ttk.Frame(self)
        glow_row.pack(fill="x", padx=10, pady=(0, 4))
        ttk.Checkbutton(
            glow_row,
            text="Let lamps/screens glow (shaders) - turn off for cinematics "
                 "with your own lighting",
            variable=self.enable_glow,
        ).pack(anchor="w")

        action = ttk.Frame(self)
        action.pack(fill="x", **pad)
        self.convert_btn = ttk.Button(action, text="CONVERT",
                                       command=self._on_convert_clicked)
        self.convert_btn.pack(side="left")
        self.open_export_btn = ttk.Button(action, text="Open Export Folder",
                                           command=self._open_export_folder,
                                           state="disabled")
        self.open_export_btn.pack(side="left", padx=(8, 0))
        self.status_label = ttk.Label(action, text="", foreground=COLOR_GOLD)
        self.status_label.pack(side="left", padx=(16, 0))

        log_frame = ttk.LabelFrame(self, text="Log")
        log_frame.pack(fill="both", expand=True, **pad)
        self.log_text = tk.Text(log_frame, wrap="word", font=("Consolas", 9),
                                 state="disabled", background="#070d20",
                                 foreground="#a9c2ff", insertbackground=COLOR_TEXT,
                                 relief="flat", borderwidth=0)
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical",
                                    command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")

    def _path_row(self, parent, label, var, browse_cmd, is_dir=False, pack_only=False):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text=label, width=38, anchor="w").pack(side="left")
        ttk.Entry(row, textvariable=var).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(row, text="Browse...", command=browse_cmd).pack(side="left")
        return row

    # --------------------------------------------------------- browsing
    def _browse_blender(self):
        path = filedialog.askopenfilename(
            title="Choose blender.exe", filetypes=[("blender.exe", "blender.exe")])
        if path:
            self.blender_path.set(path)

    def _browse_gamebase(self):
        path = filedialog.askdirectory(title="Choose your JKA GameData/base folder")
        if path:
            self.gamebase_path.set(path)

    def _browse_bsp(self):
        path = filedialog.askopenfilename(
            title="Choose a .bsp file", filetypes=[(".bsp files", "*.bsp")])
        if path:
            self.bsp_path.set(path)

    def _browse_pk3(self):
        path = filedialog.askopenfilename(
            title="Choose a .pk3 file", filetypes=[(".pk3 files", "*.pk3")])
        if path:
            self.pk3_path.set(path)
            self._load_pk3_bsp_list(path)

    def _browse_export(self):
        path = filedialog.askdirectory(title="Choose the export folder")
        if path:
            self.export_path.set(path)

    def _on_source_mode_change(self):
        if self.source_mode.get() == "bsp":
            self.bsp_row.pack(fill="x", padx=8, pady=2)
            self.pk3_row.pack_forget()
            self.pk3_list_frame.pack_forget()
        else:
            self.bsp_row.pack_forget()
            self.pk3_row.pack(fill="x", padx=8, pady=2)
            self.pk3_list_frame.pack(fill="both", expand=False, padx=8, pady=(2, 8))

    def _load_pk3_bsp_list(self, pk3_path):
        self.pk3_listbox.delete(0, "end")
        self.pk3_bsp_entries = []
        try:
            entries = list_bsp_in_pk3(pk3_path)
        except Exception as e:
            messagebox.showerror("Error reading .pk3", str(e))
            return
        if not entries:
            self._log("No .bsp files found in this .pk3 (maps/ folder).")
            return
        self.pk3_bsp_entries = entries
        for entry in entries:
            self.pk3_listbox.insert("end", entry.split("/", 1)[1])
        self.pk3_listbox.selection_set(0)

    # --------------------------------------------------------------- log
    def _log(self, line):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line.rstrip("\n") + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _poll_log_queue(self):
        try:
            while True:
                line = self.work_queue.get_nowait()
                if line is None:
                    self._on_job_finished()
                else:
                    self._log(line)
        except queue.Empty:
            pass
        self.after(100, self._poll_log_queue)

    # ------------------------------------------------------------ convert
    def _on_convert_clicked(self):
        if self.busy:
            return

        blender = self.blender_path.get().strip()
        if not blender or not os.path.isfile(blender):
            messagebox.showerror("Blender not found",
                                  "Pick a valid blender.exe file first.")
            return
        has_addon = addon_installed_for(blender)
        if has_addon is False:
            if not messagebox.askyesno(
                    "Add-on not found",
                    "The 'Import id Tech 3 BSP' add-on (SomaZ) doesn't seem "
                    "to be installed for this Blender version.\n\n"
                    "Continue anyway?"):
                return

        gamebase = self.gamebase_path.get().strip()

        bsp_targets = []
        if self.source_mode.get() == "bsp":
            bsp_path = self.bsp_path.get().strip()
            if not bsp_path or not os.path.isfile(bsp_path):
                messagebox.showerror("No .bsp picked",
                                      "Pick a .bsp file first.")
                return
            bsp_targets.append(("direct", bsp_path))
        else:
            pk3_path = self.pk3_path.get().strip()
            if not pk3_path or not os.path.isfile(pk3_path):
                messagebox.showerror("No .pk3 picked",
                                      "Pick a .pk3 file first.")
                return
            selection = self.pk3_listbox.curselection()
            if not selection:
                messagebox.showerror("No map picked",
                                      "Pick one or more maps from the list.")
                return
            bsp_targets.append(("pk3", pk3_path,
                                 [self.pk3_bsp_entries[i] for i in selection]))

        export_dir = self.export_path.get().strip() or None
        enable_glow = self.enable_glow.get()

        self._save_current_config()
        self.busy = True
        self.convert_btn.configure(state="disabled")
        self.open_export_btn.configure(state="disabled")
        self.status_label.configure(text="Working...")
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

        self._last_export_dir = export_dir
        thread = threading.Thread(
            target=self._run_jobs,
            args=(blender, gamebase, bsp_targets, export_dir, enable_glow),
            daemon=True)
        thread.start()

    def _save_current_config(self):
        self.cfg.update({
            "source_mode": self.source_mode.get(),
            "blender_path": self.blender_path.get().strip(),
            "gamebase_path": self.gamebase_path.get().strip(),
            "bsp_path": self.bsp_path.get().strip(),
            "pk3_path": self.pk3_path.get().strip(),
            "export_path": self.export_path.get().strip(),
            "enable_glow": self.enable_glow.get(),
        })
        save_config(self.cfg)

    @staticmethod
    def _run_blender_once(blender, script, bsp_file, gamebase, export_dir,
                           enable_glow, log):
        cmd = [blender, "--python", script, "--"]
        if gamebase:
            cmd += ["--gamebase", gamebase]
        if export_dir:
            cmd += ["--outdir", export_dir]
        if not enable_glow:
            cmd.append("--no-glow")
        cmd.append(bsp_file)

        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0)
        for line in proc.stdout:
            log(line)
        proc.wait()
        return proc.returncode

    def _run_jobs(self, blender, gamebase, bsp_targets, export_dir, enable_glow):
        log = self.work_queue.put
        bsp_files = []
        try:
            for target in bsp_targets:
                if target[0] == "direct":
                    bsp_files.append(target[1])
                else:
                    _, pk3_path, entries = target
                    extracted = extract_pk3(pk3_path, log)
                    for entry in entries:
                        bsp_files.append(os.path.join(extracted, entry))

            script = os.path.join(_script_dir(), "blender_bsp_to_fbx.py")
            ok_count = 0
            for bsp_file in bsp_files:
                log(f"\n=== {os.path.basename(bsp_file)} ===")
                returncode = self._run_blender_once(
                    blender, script, bsp_file, gamebase, export_dir,
                    enable_glow, log)
                if returncode != 0 and gamebase:
                    # A small number of maps crash Blender outright (a
                    # native bug in the BSP importer add-on, not in this
                    # tool) the moment a second search path - the
                    # GAMEBASE fallback - gets added. Retry once with
                    # just the mod's own folder; that avoids the crash,
                    # at the cost of possibly missing a few stock-game
                    # textures for this one map.
                    log(f"[gui] '{os.path.basename(bsp_file)}' crashed Blender, "
                        f"retrying without GAMEBASE fallback textures...")
                    returncode = self._run_blender_once(
                        blender, script, bsp_file, None, export_dir,
                        enable_glow, log)
                if returncode == 0:
                    ok_count += 1
                else:
                    log(f"[gui] '{os.path.basename(bsp_file)}' failed "
                        f"(exit code {returncode}).")

            log(f"\nDone: {ok_count}/{len(bsp_files)} map(s) converted.")
        except Exception as e:
            log(f"[gui] Unexpected error: {e}")
        finally:
            self.work_queue.put(None)

    def _on_job_finished(self):
        self.busy = False
        self.convert_btn.configure(state="normal")
        self.status_label.configure(text="Done")
        self.open_export_btn.configure(state="normal")

    def _open_export_folder(self):
        target = self._last_export_dir
        if not target:
            if self.source_mode.get() == "bsp" and self.bsp_path.get():
                mod_root = self.bsp_path.get().replace("\\", "/").split("/maps/")[0]
                target = os.path.join(mod_root, "fbx_export")
            elif self.extracted_pk3_dir:
                target = os.path.join(self.extracted_pk3_dir, "fbx_export")
        if target and os.path.isdir(target):
            os.startfile(target)
        else:
            messagebox.showinfo("Export folder", "Can't find the export folder yet.")

    def _on_close(self):
        self._save_current_config()
        self.destroy()


if __name__ == "__main__":
    app = App()
    app.mainloop()
