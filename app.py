"""MP3 Downloader: a small window around yt-dlp for saving YouTube videos,
playlists and whole channels as MP3 files.

Runs with the Python bundled in "MP3 Downloader.app" (see install.sh).
Extra modes for testing:
    app.py --selftest            open the window, then close it after a moment
    app.py --cli URL OUTDIR      run one download without a window
"""

import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

APP_NAME = "MP3 Downloader"
HERE = Path(__file__).resolve().parent
BIN_DIR = HERE / "bin"
SETTINGS_DIR = Path.home() / "Library" / "Application Support" / APP_NAME
SETTINGS_FILE = SETTINGS_DIR / "settings.json"
DEFAULT_OUT = Path.home() / "Music" / APP_NAME

QUALITIES = {
    "Best (about 245 kbps)": "0",
    "320 kbps": "320K",
    "192 kbps": "192K",
    "128 kbps (smaller files)": "128K",
}
BROWSERS = ["None", "Safari", "Chrome", "Firefox", "Brave", "Edge"]

# One line per progress update, fields separated by a character that never
# appears in numbers: downloaded, total, speed, eta, title.
PROGRESS_MARK = "@@PROG@@"
PROGRESS_TEMPLATE = (
    "download:" + PROGRESS_MARK
    + "%(progress.downloaded_bytes)s\t%(progress.total_bytes,progress.total_bytes_estimate)s"
    + "\t%(progress.speed)s\t%(progress.eta)s\t%(info.title)s"
)
CHANNEL_RE = re.compile(
    r"^(https?://)?(www\.|m\.)?youtube\.com/(@[^/?#]+|channel/[^/?#]+|c/[^/?#]+|user/[^/?#]+)/?(\?.*)?$",
    re.I,
)


# ------------------------------------------------------------------ helpers

def load_settings():
    try:
        return json.loads(SETTINGS_FILE.read_text())
    except Exception:
        return {}


def save_settings(data):
    try:
        SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(data, indent=2))
    except Exception:
        pass


def tool_env():
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([str(BIN_DIR), env.get("PATH", "/usr/bin:/bin")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def ffmpeg_location():
    if (BIN_DIR / "ffmpeg").exists():
        return str(BIN_DIR)
    found = shutil.which("ffmpeg")
    return str(Path(found).parent) if found else None


def normalise_url(url, include_all_tabs):
    """A bare channel link downloads Videos, Shorts and Live as separate lists.
    Unless asked for everything, point it at the Videos tab only."""
    url = url.strip()
    if not include_all_tabs:
        m = CHANNEL_RE.match(url)
        if m:
            base = url.split("?", 1)[0].rstrip("/")
            if not base.lower().startswith("http"):
                base = "https://" + base
            return base + "/videos"
    return url


def build_command(urls, out_dir, quality="0", skip_done=True, cover_art=True, browser="None"):
    out_dir = Path(out_dir)
    cmd = [sys.executable, "-m", "yt_dlp",
           "--newline", "--progress", "--no-color",
           "--progress-template", PROGRESS_TEMPLATE,
           "--ignore-errors", "--no-overwrites", "--continue", "--no-mtime",
           "--yes-playlist",
           "--format", "bestaudio/best",
           "--extract-audio", "--audio-format", "mp3", "--audio-quality", quality,
           "--embed-metadata",
           "--parse-metadata", "%(playlist_title,channel,uploader|)s:%(meta_album)s",
           "--retries", "10", "--fragment-retries", "10", "--extractor-retries", "5",
           "--sleep-requests", "0.5", "--sleep-interval", "1", "--max-sleep-interval", "4",
           "--paths", str(out_dir),
           "--output", "%(playlist_title,channel,uploader|Singles)s/%(title).150B.%(ext)s",
           "--trim-filenames", "200"]
    ff = ffmpeg_location()
    if ff:
        cmd += ["--ffmpeg-location", ff]
    if cover_art:
        cmd += ["--embed-thumbnail", "--convert-thumbnails", "jpg",
                # crop the cover to a square, like an album sleeve
                "--postprocessor-args",
                "ThumbnailsConvertor+FFmpeg_o:-c:v mjpeg -vf crop=\"'if(gt(ih,iw),iw,ih)':'if(gt(iw,ih),ih,iw)'\""]
    if skip_done:
        cmd += ["--download-archive", str(out_dir / ".downloaded-archive.txt")]
    if browser and browser != "None":
        cmd += ["--cookies-from-browser", browser.lower()]
    cmd += ["--"] + list(urls)
    return cmd


class Job:
    """Runs one yt-dlp process and turns its output into simple events."""

    ITEM_RE = re.compile(r"\[download\] Downloading item (\d+) of (\d+)")
    PLAYLIST_RE = re.compile(r"\[download\] Downloading playlist: (.*)")
    PAGE_RE = re.compile(r"Downloading page (\d+)")
    CONVERT_RE = re.compile(r"\[ExtractAudio\] Destination: (.*)")
    ALREADY_MP3_RE = re.compile(r"\[ExtractAudio\] Not converting audio (.*?); file is already")
    SKIP_RE = re.compile(r"has already been (recorded in the archive|downloaded)")

    def __init__(self, cmd, emit):
        self.cmd = cmd
        self.emit = emit  # callable(kind, data)
        self.proc = None
        self.stopped = False
        self.counts = {"done": 0, "skipped": 0, "failed": 0}
        self.errors = []

    def run(self):
        try:
            self.proc = subprocess.Popen(
                self.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, env=tool_env(), start_new_session=True,
                text=True, encoding="utf-8", errors="replace", bufsize=1)
        except Exception as e:  # pragma: no cover
            self.emit("finished", {"ok": False, "message": f"Could not start yt-dlp: {e}", **self.counts})
            return
        for raw in self.proc.stdout:
            self.handle_line(raw.rstrip("\r\n"))
        code = self.proc.wait()
        self.finish(code)

    def handle_line(self, line):
        if not line:
            return
        if line.startswith(PROGRESS_MARK):
            parts = line[len(PROGRESS_MARK):].split("\t", 4)
            if len(parts) == 5:
                def num(s):
                    try:
                        return float(s)
                    except ValueError:
                        return None
                got, total, speed, eta, title = parts
                self.emit("progress", {"got": num(got), "total": num(total), "speed": num(speed),
                                       "eta": num(eta), "title": title})
            return
        self.emit("log", line)
        m = self.ITEM_RE.search(line)
        if m:
            self.emit("item", {"index": int(m.group(1)), "count": int(m.group(2))})
            return
        m = self.PLAYLIST_RE.search(line)
        if m:
            self.emit("status", f"Playlist: {m.group(1)}")
            return
        m = self.PAGE_RE.search(line)
        if m and ("youtube:tab" in line or "playlist" in line.lower()):
            self.emit("status", f"Fetching the list of videos (page {m.group(1)})…")
            return
        if self.CONVERT_RE.search(line):
            self.counts["done"] += 1
            self.emit("status", "Converting to MP3…")
            self.emit("counts", dict(self.counts))
            return
        if self.ALREADY_MP3_RE.search(line):
            self.counts["done"] += 1
            self.emit("counts", dict(self.counts))
            return
        if line.startswith("[download]") and self.SKIP_RE.search(line):
            self.counts["skipped"] += 1
            self.emit("counts", dict(self.counts))
            return
        if line.startswith("ERROR:"):
            self.counts["failed"] += 1
            self.errors.append(line)
            self.emit("counts", dict(self.counts))
            return
        if line.startswith("[EmbedThumbnail]"):
            self.emit("status", "Adding cover art…")
        elif line.startswith("[Metadata]"):
            self.emit("status", "Adding title and artist…")

    def finish(self, code):
        c = self.counts
        summary = f"{c['done']} saved, {c['skipped']} skipped (already had them), {c['failed']} failed"
        if self.stopped:
            self.emit("finished", {"ok": False, "message": f"Stopped. {summary}.", **c})
        elif code == 0 or (c["done"] + c["skipped"]) > 0:
            self.emit("finished", {"ok": c["failed"] == 0, "message": f"Finished: {summary}.", **c})
        else:
            hint = explain_error("\n".join(self.errors))
            self.emit("finished", {"ok": False, "message": f"Download failed. {hint}", **c})

    def stop(self):
        self.stopped = True
        p = self.proc
        if not p or p.poll() is not None:
            return
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except Exception:
            p.terminate()

        def hard_kill():
            time.sleep(4)
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except Exception:
                    pass
        threading.Thread(target=hard_kill, daemon=True).start()


def explain_error(text):
    t = text.lower()
    if "sign in to confirm" in t or "not a bot" in t:
        return ("YouTube wants proof you're not a robot. Under Options, pick the browser you use "
                "for YouTube in \"Use browser login\", then try again.")
    if "unsupported url" in t:
        return "That link isn't supported. Copy the link straight from the address bar."
    if "private video" in t or "members-only" in t or "join this channel" in t:
        return "That video is private or members-only."
    if "http error 429" in t or "too many requests" in t:
        return "YouTube is limiting downloads. Wait an hour, then press Download again (finished files are skipped)."
    if "unable to download" in t or "urlopen error" in t or "network" in t or "timed out" in t:
        return "Check the internet connection and try again."
    if "ffmpeg" in t:
        return "The audio converter had a problem. Run the installer again to repair it."
    return "Press \"Update yt-dlp\" and try again; YouTube changes often."


def update_ytdlp(timeout=180):
    """Upgrade yt-dlp inside the bundled Python. Returns (ok, message)."""
    before = ytdlp_version()
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--upgrade", "--quiet",
             "--disable-pip-version-check", "--no-warn-script-location", "yt-dlp[default]"],
            capture_output=True, text=True, timeout=timeout, env=tool_env())
    except subprocess.TimeoutExpired:
        return False, "Update timed out (slow internet?)."
    except Exception as e:
        return False, f"Update failed: {e}"
    if r.returncode != 0:
        return False, "Update failed: " + (r.stderr.strip().splitlines() or ["unknown error"])[-1]
    after = ytdlp_version()
    if after != before:
        return True, f"yt-dlp updated: {before} → {after}"
    return True, f"yt-dlp is up to date ({after})."


def ytdlp_version():
    try:
        r = subprocess.run([sys.executable, "-m", "yt_dlp", "--version"],
                           capture_output=True, text=True, timeout=60, env=tool_env())
        return r.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def human_size(n):
    if n is None:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_eta(s):
    if s is None:
        return ""
    s = int(s)
    return f"{s // 60}:{s % 60:02d} left" if s >= 60 else f"{s}s left"


# ------------------------------------------------------------------ window

def run_gui(selftest=False):
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    from tkinter.scrolledtext import ScrolledText

    settings = load_settings()
    root = tk.Tk()
    root.title(APP_NAME)
    root.minsize(620, 520)
    root.geometry("720x600")
    try:
        root.tk.call("tk", "appname", APP_NAME)
    except tk.TclError:
        pass

    events = queue.Queue()
    state = {"job": None, "busy_updating": False, "item": (0, 0)}

    url_var = tk.StringVar()
    out_var = tk.StringVar(value=settings.get("out_dir", str(DEFAULT_OUT)))
    quality_var = tk.StringVar(value=settings.get("quality", next(iter(QUALITIES))))
    if quality_var.get() not in QUALITIES:
        quality_var.set(next(iter(QUALITIES)))
    skip_var = tk.BooleanVar(value=settings.get("skip_done", True))
    cover_var = tk.BooleanVar(value=settings.get("cover_art", True))
    tabs_var = tk.BooleanVar(value=settings.get("all_tabs", False))
    browser_var = tk.StringVar(value=settings.get("browser", "None"))
    status_var = tk.StringVar(value="Paste a YouTube link (video, playlist or channel) and press Download.")
    item_var = tk.StringVar(value="")
    detail_var = tk.StringVar(value="")
    counts_var = tk.StringVar(value="")

    pad = {"padx": 14}
    frame = ttk.Frame(root, padding=(0, 12, 0, 12))
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(0, weight=1)

    # link
    ttk.Label(frame, text="Link (video, playlist or channel):").grid(row=0, column=0, sticky="w", **pad)
    url_row = ttk.Frame(frame)
    url_row.grid(row=1, column=0, sticky="ew", pady=(4, 10), **pad)
    url_row.columnconfigure(0, weight=1)
    url_entry = ttk.Entry(url_row, textvariable=url_var)
    url_entry.grid(row=0, column=0, sticky="ew")

    def paste():
        try:
            url_var.set(root.clipboard_get().strip())
        except tk.TclError:
            pass
        url_entry.icursor("end")
    ttk.Button(url_row, text="Paste", command=paste).grid(row=0, column=1, padx=(6, 0))
    ttk.Button(url_row, text="Clear", command=lambda: url_var.set("")).grid(row=0, column=2, padx=(6, 0))

    # folder
    ttk.Label(frame, text="Save MP3s in:").grid(row=2, column=0, sticky="w", **pad)
    out_row = ttk.Frame(frame)
    out_row.grid(row=3, column=0, sticky="ew", pady=(4, 10), **pad)
    out_row.columnconfigure(0, weight=1)
    ttk.Entry(out_row, textvariable=out_var).grid(row=0, column=0, sticky="ew")

    def choose_folder():
        d = filedialog.askdirectory(initialdir=out_var.get() or str(Path.home()), title="Save MP3s in")
        if d:
            out_var.set(d)

    def open_folder():
        p = Path(out_var.get()).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["open", str(p)] if sys.platform == "darwin" else ["xdg-open", str(p)])
    ttk.Button(out_row, text="Choose…", command=choose_folder).grid(row=0, column=1, padx=(6, 0))
    ttk.Button(out_row, text="Open Folder", command=open_folder).grid(row=0, column=2, padx=(6, 0))

    # options
    opts = ttk.LabelFrame(frame, text="Options", padding=(10, 6))
    opts.grid(row=4, column=0, sticky="ew", pady=(0, 10), **pad)
    ttk.Label(opts, text="Quality:").grid(row=0, column=0, sticky="w")
    ttk.Combobox(opts, textvariable=quality_var, values=list(QUALITIES), state="readonly", width=24) \
        .grid(row=0, column=1, sticky="w", padx=(6, 20))
    ttk.Label(opts, text="Use browser login:").grid(row=0, column=2, sticky="w")
    ttk.Combobox(opts, textvariable=browser_var, values=BROWSERS, state="readonly", width=10) \
        .grid(row=0, column=3, sticky="w", padx=(6, 0))
    ttk.Checkbutton(opts, text="Skip videos already downloaded", variable=skip_var) \
        .grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
    ttk.Checkbutton(opts, text="Add cover art", variable=cover_var) \
        .grid(row=1, column=2, columnspan=2, sticky="w", pady=(6, 0))
    ttk.Checkbutton(opts, text="Channels: also get Shorts and past live streams", variable=tabs_var) \
        .grid(row=2, column=0, columnspan=4, sticky="w", pady=(4, 0))

    # buttons
    btn_row = ttk.Frame(frame)
    btn_row.grid(row=5, column=0, sticky="ew", pady=(0, 10), **pad)
    download_btn = ttk.Button(btn_row, text="⬇  Download MP3s", command=lambda: start())
    download_btn.pack(side="left")
    stop_btn = ttk.Button(btn_row, text="Stop", command=lambda: stop(), state="disabled")
    stop_btn.pack(side="left", padx=(8, 0))
    update_btn = ttk.Button(btn_row, text="Update yt-dlp", command=lambda: run_update(manual=True))
    update_btn.pack(side="right")

    # progress
    prog = ttk.Frame(frame)
    prog.grid(row=6, column=0, sticky="ew", **pad)
    prog.columnconfigure(0, weight=1)
    ttk.Label(prog, textvariable=status_var, wraplength=660).grid(row=0, column=0, sticky="w")
    ttk.Label(prog, textvariable=item_var).grid(row=1, column=0, sticky="w", pady=(6, 0))
    overall_bar = ttk.Progressbar(prog, mode="determinate", maximum=100)
    overall_bar.grid(row=2, column=0, sticky="ew", pady=(2, 6))
    ttk.Label(prog, textvariable=detail_var).grid(row=3, column=0, sticky="w")
    file_bar = ttk.Progressbar(prog, mode="determinate", maximum=100)
    file_bar.grid(row=4, column=0, sticky="ew", pady=(2, 4))
    ttk.Label(prog, textvariable=counts_var).grid(row=5, column=0, sticky="w")

    # log
    frame.rowconfigure(7, weight=1)
    log_box = ScrolledText(frame, height=8, wrap="word", state="disabled", font=("Menlo", 11))
    log_box.grid(row=7, column=0, sticky="nsew", pady=(8, 0), **pad)

    def log(text):
        log_box.configure(state="normal")
        log_box.insert("end", text + "\n")
        lines = int(log_box.index("end-1c").split(".")[0])
        if lines > 3000:
            log_box.delete("1.0", f"{lines - 3000}.0")
        log_box.see("end")
        log_box.configure(state="disabled")

    def remember():
        save_settings({**load_settings(), "out_dir": out_var.get(), "quality": quality_var.get(), "skip_done": skip_var.get(),
                       "cover_art": cover_var.get(), "all_tabs": tabs_var.get(), "browser": browser_var.get()})

    def set_busy(busy):
        download_btn.configure(state="disabled" if busy or state["busy_updating"] else "normal")
        update_btn.configure(state="disabled" if busy or state["busy_updating"] else "normal")
        stop_btn.configure(state="normal" if busy else "disabled")

    def start():
        urls = [normalise_url(u, tabs_var.get()) for u in url_var.get().split() if u.strip()]
        if not urls:
            messagebox.showinfo(APP_NAME, "Paste a YouTube link first.")
            return
        out = Path(out_var.get().strip() or DEFAULT_OUT).expanduser()
        try:
            out.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            messagebox.showerror(APP_NAME, f"Can't use that folder:\n{e}")
            return
        out_var.set(str(out))
        remember()
        cmd = build_command(urls, out, QUALITIES[quality_var.get()], skip_var.get(), cover_var.get(),
                            browser_var.get())
        state["item"] = (0, 0)
        overall_bar.configure(mode="indeterminate")
        overall_bar.start(12)
        file_bar["value"] = 0
        item_var.set("")
        detail_var.set("")
        counts_var.set("")
        status_var.set("Starting…")
        log("─" * 40)
        log("Downloading: " + " ".join(urls))
        job = Job(cmd, lambda kind, data: events.put((kind, data)))
        state["job"] = job
        set_busy(True)
        threading.Thread(target=job.run, daemon=True).start()

    def stop():
        job = state["job"]
        if job:
            status_var.set("Stopping…")
            job.stop()

    def run_update(manual):
        if state["job"] or state["busy_updating"]:
            return
        state["busy_updating"] = True
        set_busy(False)
        status_var.set("Checking for yt-dlp updates…")

        def work():
            ok, msg = update_ytdlp()
            events.put(("updated", {"ok": ok, "message": msg, "manual": manual}))
        threading.Thread(target=work, daemon=True).start()

    def handle(kind, data):
        if kind == "log":
            log(data)
        elif kind == "status":
            status_var.set(data)
        elif kind == "item":
            idx, count = data["index"], data["count"]
            state["item"] = (idx, count)
            overall_bar.stop()
            overall_bar.configure(mode="determinate")
            overall_bar["value"] = (idx - 1) / max(count, 1) * 100
            item_var.set(f"Video {idx} of {count}")
        elif kind == "progress":
            if state["item"][1] == 0:
                overall_bar.stop()
                overall_bar.configure(mode="determinate")
                item_var.set("Video 1 of 1")
                state["item"] = (1, 1)
            got, total = data["got"], data["total"]
            pct = (got / total * 100) if got is not None and total else 0
            file_bar["value"] = pct
            idx, count = state["item"]
            overall_bar["value"] = ((idx - 1) + pct / 100) / max(count, 1) * 100
            status_var.set(f"Downloading: {data['title']}")
            speed = f"{human_size(data['speed'])}/s" if data["speed"] else ""
            detail_var.set("   ".join(x for x in (f"{pct:.0f}%", f"{human_size(got)} of {human_size(total)}",
                                                    speed, human_eta(data["eta"])) if x))
        elif kind == "counts":
            c = data
            counts_var.set(f"Saved: {c['done']}    Skipped: {c['skipped']}    Failed: {c['failed']}")
        elif kind == "finished":
            state["job"] = None
            overall_bar.stop()
            overall_bar.configure(mode="determinate")
            overall_bar["value"] = 100 if data["ok"] else overall_bar["value"]
            file_bar["value"] = 100 if data["ok"] else file_bar["value"]
            detail_var.set("")
            counts_var.set(f"Saved: {data['done']}    Skipped: {data['skipped']}    Failed: {data['failed']}")
            status_var.set(data["message"])
            log(data["message"])
            set_busy(False)
            if not selftest and data["failed"] and data["done"] == 0 and data["skipped"] == 0:
                messagebox.showwarning(APP_NAME, data["message"])
        elif kind == "updated":
            state["busy_updating"] = False
            set_busy(bool(state["job"]))
            status_var.set(data["message"] if (data["manual"] or not data["ok"])
                           else "Ready. Paste a link and press Download.")
            log(data["message"])
            if data["ok"]:
                save_settings({**load_settings(), "last_update": time.time()})

    def poll():
        try:
            while True:
                kind, data = events.get_nowait()
                handle(kind, data)
        except queue.Empty:
            pass
        root.after(100, poll)

    def on_close():
        if state["job"]:
            if not messagebox.askyesno(APP_NAME, "A download is running. Stop it and quit?"):
                return
            state["job"].stop()
        remember()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.bind("<Return>", lambda e: start() if str(download_btn["state"]) == "normal" else None)
    url_entry.focus_set()
    root.after(100, poll)

    if not ffmpeg_location():
        log("Warning: ffmpeg is missing. Run the installer again to repair the app.")

    # Keep yt-dlp fresh: check for an update at most once every 12 hours.
    if not selftest and time.time() - settings.get("last_update", 0) > 12 * 3600:
        root.after(300, lambda: run_update(manual=False))

    if selftest:
        def finish_selftest():
            print("selftest: window built OK, Tk", root.tk.call("info", "patchlevel"))
            root.destroy()
        root.after(1500, finish_selftest)

    # Bring the window to the front on macOS.
    root.lift()
    root.attributes("-topmost", True)
    root.after(400, lambda: root.attributes("-topmost", False))
    root.mainloop()


def run_cli(url, out_dir):
    cmd = build_command([normalise_url(url, False)], out_dir)
    result = {}

    def emit(kind, data):
        if kind == "progress":
            return
        print(f"[{kind}] {data}", flush=True)
        if kind == "finished":
            result.update(data)
    Job(cmd, emit).run()
    return 0 if result.get("done", 0) + result.get("skipped", 0) > 0 else 1


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--cli":
        sys.exit(run_cli(sys.argv[2], sys.argv[3]))
    run_gui(selftest="--selftest" in sys.argv)
