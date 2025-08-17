# youtube_downloader_tkinter.py
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import yt_dlp
import re
import time
import io
import urllib.request
import urllib.parse
import json

# Try to import Pillow for thumbnail display
try:
    from PIL import Image, ImageTk
    PIL_AVAILABLE = True
except Exception:
    PIL_AVAILABLE = False

# -------------------
# Helper formatters
# -------------------
def format_time(seconds):
    if seconds is None:
        return "?"
    try:
        s = int(seconds)
    except:
        return "?"
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h}h {m}m {s}s"
    elif m > 0:
        return f"{m}m {s}s"
    else:
        return f"{s}s"

def format_speed(speed):
    if not speed:
        return "?"
    try:
        sp = float(speed)
    except:
        return "?"
    units = ["B/s", "KB/s", "MB/s", "GB/s"]
    idx = 0
    while sp >= 1024 and idx < len(units) - 1:
        sp /= 1024.0
        idx += 1
    return f"{sp:.2f} {units[idx]}"

def normalize_label(raw):
    """Normalize possible labels like '1080' or '1080p' to '1080p'"""
    if raw is None:
        return None
    m = re.search(r'(\d{2,4})', str(raw))
    if m:
        return f"{m.group(1)}p"
    s = str(raw).strip()
    return s

# -------------------
# Title fetching functions
# -------------------
def title_from_oembed(url):
    """Get title from YouTube oembed API"""
    api = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(url, safe="")
    try:
        with urllib.request.urlopen(api, timeout=8) as resp:
            return json.load(resp).get("title")
    except Exception:
        return None

def get_video_title(info, url):
    """Get the best available title for a video"""
    title = info.get("title")
    if not title or re.match(r"youtube video #[\w-]+", title, re.I):
        oembed_title = title_from_oembed(url)
        if oembed_title:
            title = oembed_title
    return title or "Unknown Video"

def get_playlist_title(info):
    """Get playlist title only"""
    return info.get('title', 'Unknown Playlist')

# -------------------
# Global gui state
# -------------------
quality_map = {}  # display_label -> yt-dlp format string
fetch_after_id = None
thumbnail_photo = None  # keep reference
fetch_in_progress = False

# -------------------
# Progress hook
# -------------------
def progress_hook(d):
    # Runs in yt-dlp thread — schedule UI updates on main thread
    status = d.get('status')
    if status == 'downloading':
        pct_raw = d.get('_percent_str', '0.0%').replace('%','').strip()
        try:
            pct = float(pct_raw)
        except:
            pct = 0.0
        eta = format_time(d.get('eta'))
        speed = format_speed(d.get('speed'))
        info = d.get('info_dict', {}) or {}
        title = info.get('title', 'Unknown')
        playlist_index = info.get('playlist_index')
        total = info.get('playlist_count') or info.get('n_entries') or '?'

        if playlist_index:
            status_text = f"Downloading video {playlist_index} of {total}: {title} — ETA: {eta} @ {speed}"
        else:
            status_text = f"Downloading: {title} — ETA: {eta} @ {speed}"

        # Post UI changes to main thread
        root.after(0, lambda: progress_var.set(pct))
        root.after(0, progress_bar.update_idletasks)  # <-- force refresh of progress bar


    elif status == 'finished':
        root.after(0, lambda: status_var.set("Download finished. Processing file..."))
        root.after(0, lambda: progress_var.set(100.0))

# -------------------
# Fetch qualities (optimized)
# -------------------
def _build_format_candidates(formats):
    """
    Build normalized labels and pick best format_id for each label.
    Ignores webm. Prefers mp4 when multiple exts available for a label.
    Returns list of (display_label, format_code)
    """
    buckets = {}  # label -> list of format dicts
    ext_set = set()

    for f in formats:
        ext = (f.get('ext') or '').lower()
        if ext == 'webm':
            continue  # ignore webm
        ext_set.add(ext)

        # Prefer video formats (vcodec != none), else audio-only
        if f.get('vcodec') != 'none':
            label_raw = f.get('format_note') or f.get('height') or f.get('format')
        else:
            # audio only
            abr = f.get('abr')
            label_raw = f"audio {int(abr)}kbps" if abr else "audio"

        label = normalize_label(label_raw)
        if label is None:
            label = f.get('format') or 'unknown'

        buckets.setdefault(label, []).append(f)

    # pick best candidate per label
    label_to_formatcode = {}
    for label, flist in buckets.items():
        mp4_candidates = [x for x in flist if (x.get('ext') or '').lower() == 'mp4']
        chosen = None
        if mp4_candidates:
            mp4_candidates_sorted = sorted(mp4_candidates, key=lambda x: (x.get('height') or 0, x.get('abr') or 0), reverse=True)
            chosen = mp4_candidates_sorted[0]
        else:
            flist_sorted = sorted(flist, key=lambda x: (x.get('height') or 0, x.get('abr') or 0), reverse=True)
            chosen = flist_sorted[0]

        vcodec = chosen.get('vcodec')
        acodec = chosen.get('acodec')
        fid = chosen.get('format_id') or chosen.get('format')
        if fid is None:
            fmt_code = 'best'
        else:
            if vcodec and vcodec != 'none' and (not acodec or acodec == 'none'):
                fmt_code = f"{fid}+bestaudio/best"
            else:
                fmt_code = fid

        exts_for_label = set((x.get('ext') or '').lower() for x in flist if (x.get('ext') or '').lower() != 'webm')
        if len(ext_set) == 1:
            ext_display = list(ext_set)[0]
        elif len(exts_for_label) == 1:
            ext_display = list(exts_for_label)[0]
        else:
            ext_display = 'mp4' if 'mp4' in exts_for_label else sorted(exts_for_label)[0]

        display_label = f"{label} ({ext_display})" if not label.lower().startswith('audio') else f"{label} ({ext_display})"
        label_to_formatcode[display_label] = fmt_code

    def sort_key(lbl):
        if lbl.lower().startswith('audio'):
            return (-1, lbl)
        m = re.search(r'(\d{2,4})', lbl)
        if m:
            return (int(m.group(1)), lbl)
        return (0, lbl)
    sorted_items = sorted(label_to_formatcode.items(), key=lambda kv: sort_key(kv[0]), reverse=True)
    return sorted_items

def set_ui_enabled(enabled: bool):
    """Enable/disable UI elements (except URL entry)."""
    state = 'readonly' if enabled else 'disabled'
    try:
        quality_dropdown.config(state=state)
    except Exception:
        pass
    try:
        download_type_dropdown.config(state=state)
    except Exception:
        pass
    try:
        out_entry.config(state='normal' if enabled else 'disabled')
    except Exception:
        pass
    try:
        browse_btn.config(state='normal' if enabled else 'disabled')
    except Exception:
        pass
    try:
        download_btn.config(state='normal' if enabled else 'disabled')
    except Exception:
        pass

# Update the fetch_qualities function (replace the existing one)
def fetch_qualities(from_user_action=False):
    """Threaded fetch; if from_user_action True, show message boxes on error"""
    global fetch_in_progress
    url = url_entry.get().strip()
    if not url:
        root.after(0, lambda: quality_dropdown.config(values=["Best"]))
        root.after(0, lambda: quality_var.set("Best"))
        root.after(0, clear_preview)
        set_ui_enabled(True)
        fetch_in_progress = False
        return

    # mark fetch started: disable other fields
    fetch_in_progress = True
    root.after(0, lambda: set_ui_enabled(False))

    def title_from_oembed(u):
        api = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(u, safe="")
        try:
            with urllib.request.urlopen(api, timeout=8) as resp:
                return json.load(resp).get("title")
        except Exception:
            return None

    def run():
        global quality_map, fetch_in_progress
        try:
            ydl_opts = {
                'quiet': True,
                'skip_download': True,
                'no_warnings': True,
                'cachedir': False,
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False, process=False)

                # Get formats
                formats = info.get('formats') or []
                
                # Handle title and thumbnail
                title = None
                thumb = info.get('thumbnail')
                
                # Case 1: Playlist
                if 'entries' in info:
                    title = info.get('title', 'Unknown Playlist')
                    # For playlists, we'll just show the playlist title
                    if not title or re.match(r"youtube (playlist|video) #[\w-]+", title, re.I):
                        title = "YouTube Playlist"
                
                # Case 2: Single video
                else:
                    title = info.get('title')
                    if not title or re.match(r"youtube video #[\w-]+", title, re.I):
                        oembed_title = title_from_oembed(url)
                        if oembed_title:
                            title = oembed_title
                        else:
                            title = "YouTube Video"
                
                # Fallback if we still don't have a title
                if not title:
                    # Try to extract from URL
                    match = re.search(r'(?:v=|youtu\.be/)([^&?\n]+)', url)
                    if match:
                        title = f"Video ID: {match.group(1)}"
                    else:
                        title = "Unknown Video"

                items = _build_format_candidates(formats)
                if not items:
                    items = [("Best", "best")]

                def ui_update():
                    quality_map.clear()
                    labels = []
                    for label, fmt in items:
                        labels.append(label)
                        quality_map[label] = fmt
                    quality_dropdown['values'] = labels
                    if labels:
                        quality_var.set(labels[0])
                    else:
                        quality_var.set("Best")

                    update_preview(title, thumb)

                    set_ui_enabled(True)
                    fetch_in_progress = False

                    if from_user_action:
                        messagebox.showinfo("Qualities Fetched", f"Found {len(labels)} formats.")
                root.after(0, ui_update)
        except Exception as e:
            if from_user_action:
                root.after(0, lambda: messagebox.showerror("Error", f"Could not fetch qualities:\n{e}"))
            root.after(0, lambda: quality_dropdown.config(values=["Best"]))
            root.after(0, lambda: quality_var.set("Best"))
            root.after(0, clear_preview)
            root.after(0, lambda: set_ui_enabled(True))
            fetch_in_progress = False

    threading.Thread(target=run, daemon=True).start()

# -------------------
# Thumbnail & title preview
# -------------------
def clear_preview():
    """Clear current preview (keeps container size fixed)."""
    global thumbnail_photo
    thumbnail_photo = None
    title_var.set("")
    if PIL_AVAILABLE:
        # set an empty image so label stays the fixed size
        thumb_label.config(image='', text='')
    else:
        thumb_label.config(text='(Install Pillow to see thumbnail)')

def update_preview(title, thumbnail_url):
    """Show video title and thumbnail (fetch thumbnail in background)."""
    global thumbnail_photo
    title_var.set(title or '')
    if not thumbnail_url or not PIL_AVAILABLE:
        if not PIL_AVAILABLE:
            thumb_label.config(text='(Install Pillow to see thumbnail)', image='')
        else:
            thumb_label.config(image='', text='')
        return

    def run_fetch_thumb():
        global thumbnail_photo
        try:
            with urllib.request.urlopen(thumbnail_url, timeout=8) as resp:
                data = resp.read()
            img = Image.open(io.BytesIO(data)).convert("RGBA")

            # Resize (scale to fit exact box). Use LANCZOS for good quality.
            img = img.resize((THUMB_W, THUMB_H), Image.LANCZOS)

            # create PhotoImage
            thumbnail_photo = ImageTk.PhotoImage(img)
            # update on main thread
            root.after(0, lambda: thumb_label.config(image=thumbnail_photo, text=''))
        except Exception:
            root.after(0, lambda: thumb_label.config(text='(thumbnail not available)', image=''))

    threading.Thread(target=run_fetch_thumb, daemon=True).start()

# -------------------
# Debounce scheduling for automatic fetch
# -------------------
def schedule_fetch(event=None):
    global fetch_after_id
    if fetch_after_id:
        root.after_cancel(fetch_after_id)
    fetch_after_id = root.after(550, lambda: fetch_qualities(from_user_action=False))

def on_url_focusout(event):
    global fetch_after_id
    if fetch_after_id:
        root.after_cancel(fetch_after_id)
        fetch_after_id = None
    fetch_qualities(from_user_action=False)

# -------------------
# Download action
# -------------------
def download_video():
    url = url_entry.get().strip()
    chosen = quality_var.get()
    download_type = download_type_var.get()
    output_folder_val = output_path.get()

    if not url:
        messagebox.showerror("Error", "Please enter a YouTube URL.")
        return
    if not output_folder_val:
        messagebox.showerror("Error", "Please select an output folder.")
        return

    if not quality_map:
        status_var.set("Fetching available qualities...")
        fetch_qualities(from_user_action=False)
        time.sleep(0.15)

    fmt_code = quality_map.get(chosen, None)
    if not fmt_code:
        fmt_code = "best"

    ydl_opts = {
        'outtmpl': (f'{output_folder_val}/%(playlist_title)s/%(playlist_index)s - %(title)s.%(ext)s'
                    if download_type == "Playlist" else f'{output_folder_val}/%(title)s.%(ext)s'),
        'format': fmt_code,
        'merge_output_format': 'mp4',
        'ignoreerrors': True,
        'noplaylist': download_type == "Video",
        'progress_hooks': [progress_hook]
    }

    def run_download():
        try:
            root.after(0, lambda: progress_var.set(0.0))
            root.after(0, lambda: status_var.set("Starting download..."))
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
            root.after(0, lambda: messagebox.showinfo("Success", "\u2705 Download completed."))
            root.after(0, lambda: status_var.set("\u2705 All downloads finished."))
        except Exception as e:
            root.after(0, lambda: messagebox.showerror("Error", f"Download failed:\n{e}"))
            root.after(0, lambda: status_var.set("\u274C Download failed."))

    threading.Thread(target=run_download, daemon=True).start()

# -------------------
# Browse folder
# -------------------
def browse_folder():
    folder = filedialog.askdirectory()
    if folder:
        output_path.set(folder)

# -------------------
# Build GUI
# -------------------
root = tk.Tk()
root.title("YouTube Downloader")
#root.geometry("760x560")
root.resizable(False, False)
padx = 12

# URL row
url_frame = tk.Frame(root)
url_frame.pack(fill='x', padx=padx, pady=(12,4))
tk.Label(url_frame, text="YouTube URL:").pack(anchor='w')
url_entry = tk.Entry(url_frame, width=120)
url_entry.pack(fill='x', pady=4)
url_entry.bind("<KeyRelease>", schedule_fetch)
url_entry.bind("<FocusOut>", on_url_focusout)
url_entry.bind("<Return>", lambda e: fetch_qualities(from_user_action=False))

# small instruction
tk.Label(root, text="(Qualities are fetched automatically when you paste/type the URL.)", fg="gray").pack(anchor='w', padx=padx)

# Quality row
q_frame = tk.Frame(root)
q_frame.pack(fill='x', padx=padx, pady=(8,4))
tk.Label(q_frame, text="Select Quality:").grid(row=0, column=0, sticky='w')
quality_var = tk.StringVar(value="Best")
quality_dropdown = ttk.Combobox(q_frame, textvariable=quality_var, values=["Best"], width=48, state='disabled')
quality_dropdown.grid(row=0, column=1, sticky='w', padx=(8,0))

# Download Type
dt_frame = tk.Frame(root)
dt_frame.pack(fill='x', padx=padx, pady=(8,4))
tk.Label(dt_frame, text="Download Type:").pack(anchor='w')
download_type_var = tk.StringVar(value="Video")
download_type_dropdown = ttk.Combobox(dt_frame, textvariable=download_type_var, values=["Video","Playlist"], state='disabled')
download_type_dropdown.pack(fill='x', pady=4)

# Output folder (fixed layout)
out_frame = tk.Frame(root)
out_frame.pack(fill='x', padx=padx, pady=(8,4))
tk.Label(out_frame, text="Select Output Folder:").grid(row=0, column=0, sticky='w')
output_path = tk.StringVar()
out_inner = tk.Frame(out_frame)
out_inner.grid(row=1, column=0, columnspan=2, sticky='w')
out_entry = tk.Entry(out_inner, textvariable=output_path, width=88, state='disabled')
out_entry.pack(side='left', padx=(0,6))
browse_btn = tk.Button(out_inner, text="Browse", command=browse_folder, state='disabled')
browse_btn.pack(side='left')

# ---------- CONFIG: thumbnail size (change these to suit) ----------
THUMB_W = 360
THUMB_H = 202
# -------------------------------------------------------------------

# Preview (thumbnail + title)
preview_frame = tk.Frame(root, relief='groove', bd=1)
preview_frame.pack(fill='x', padx=padx, pady=(10,6))

# fixed-size container for thumbnail so it won't resize the layout
thumb_container = tk.Frame(preview_frame, width=THUMB_W, height=THUMB_H)
thumb_container.pack_propagate(False)  # important: prevent children from changing size
thumb_container.pack(side='left', padx=8, pady=8)

# a label inside the fixed container to hold the image or placeholder text
if PIL_AVAILABLE:
    thumb_label = tk.Label(thumb_container, image='', width=THUMB_W, height=THUMB_H, anchor='center')
else:
    # show a text placeholder of the same size so layout remains consistent
    thumb_label = tk.Label(thumb_container, text='(Install Pillow to see thumbnail)', width=THUMB_W, height=THUMB_H, anchor='center', justify='center', wraplength=THUMB_W-10)
thumb_label.pack(expand=True, fill='both')

meta_frame = tk.Frame(preview_frame)
meta_frame.pack(fill='both', expand=True, padx=6, pady=6)

title_var = tk.StringVar(value='')
tk.Label(meta_frame, text="Title:", anchor='w').pack(anchor='nw')
tk.Label(meta_frame, textvariable=title_var, anchor='w', wraplength=520, justify='left').pack(anchor='nw')

# Progress
prog_frame = tk.Frame(root)
prog_frame.pack(fill='x', padx=padx, pady=(12,4))
tk.Label(prog_frame, text="Download Progress:").pack(anchor='w')
progress_var = tk.DoubleVar(value=0.0)
progress_bar = ttk.Progressbar(prog_frame, variable=progress_var, maximum=100)
progress_bar.pack(fill='x', pady=6)

# Status label
status_var = tk.StringVar(value="Idle")
status_label = tk.Label(root, textvariable=status_var, fg="blue", justify="left", wraplength=720)
status_label.pack(padx=padx, pady=(4,12), anchor='w')

# Buttons
btn_frame = tk.Frame(root)
btn_frame.pack(pady=8)
download_btn = tk.Button(btn_frame, text="Download", command=download_video, bg="#2ecc71", fg="white", width=14, state='disabled')
download_btn.pack(side='left', padx=8)

# Start
root.mainloop()