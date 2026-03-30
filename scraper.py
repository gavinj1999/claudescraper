import re
import threading
import urllib.parse
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
import requests
from bs4 import BeautifulSoup
from PIL import Image
import io

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif"}


# ── Image optimisation ────────────────────────────────────────────────────────

def optimize_image(data: bytes, ext: str, jpeg_quality: int, max_width: int, max_height: int) -> bytes:
    """
    Resize and/or re-compress image bytes.
    Returns optimised bytes (may equal input if nothing changed).
    """
    ext = ext.lower()
    img = Image.open(io.BytesIO(data))

    # Preserve animated GIFs as-is (Pillow can't re-save all frames easily)
    if ext == ".gif" and getattr(img, "is_animated", False):
        return data

    # Convert palette/RGBA modes that JPEG can't handle
    # Resize if needed (preserves aspect ratio)
    if max_width > 0 or max_height > 0:
        w, h = img.size
        target_w = max_width if max_width > 0 else w
        target_h = max_height if max_height > 0 else h
        if w > target_w or h > target_h:
            img.thumbnail((target_w, target_h), Image.LANCZOS)

    buf = io.BytesIO()
    if ext in (".jpg", ".jpeg"):
        if img.mode in ("RGBA", "P"):
            img = img.convert("RGB")
        img.save(buf, format="JPEG", quality=jpeg_quality, optimize=True, progressive=True)
    elif ext == ".png":
        img.save(buf, format="PNG", optimize=True)
    else:  # .gif (non-animated) or other
        img.save(buf, format=img.format or "PNG")

    return buf.getvalue()


# ── Scraping helpers ──────────────────────────────────────────────────────────

def extract_image_urls(page_url: str) -> list[str]:
    resp = requests.get(page_url, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    urls = set()
    for tag in soup.find_all("img"):
        src = tag.get("src") or tag.get("data-src") or tag.get("data-lazy-src")
        if src:
            urls.add(urllib.parse.urljoin(page_url, src))

    for tag in soup.find_all("a", href=True):
        href = urllib.parse.urljoin(page_url, tag["href"])
        if Path(urllib.parse.urlparse(href).path).suffix.lower() in IMAGE_EXTS:
            urls.add(href)

    return [
        u for u in urls
        if Path(urllib.parse.urlparse(u).path).suffix.lower() in IMAGE_EXTS
    ]


def download_and_save(
    url: str,
    dest_dir: Path,
    optimize: bool,
    jpeg_quality: int,
    max_width: int,
    max_height: int,
) -> tuple[bool, str, str]:
    """
    Returns (success, filename, size_note).
    size_note is e.g. '412 KB → 187 KB' when optimised, else '412 KB'.
    """
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15, stream=True)
        resp.raise_for_status()
        raw = resp.content

        filename = Path(urllib.parse.urlparse(url).path).name
        filename = re.sub(r"[^\w.\-]", "_", filename) or "image"
        ext = Path(filename).suffix.lower() or ".jpg"

        dest = dest_dir / filename
        counter = 1
        stem = Path(filename).stem
        while dest.exists():
            dest = dest_dir / f"{stem}_{counter}{ext}"
            counter += 1

        orig_kb = len(raw) / 1024
        size_note = f"{orig_kb:.0f} KB"

        if optimize:
            optimized = optimize_image(raw, ext, jpeg_quality, max_width, max_height)
            opt_kb = len(optimized) / 1024
            if opt_kb < orig_kb:
                size_note = f"{orig_kb:.0f} KB → {opt_kb:.0f} KB"
                raw = optimized

        dest.write_bytes(raw)
        return True, dest.name, size_note

    except Exception as exc:
        return False, "", str(exc)


# ── GUI ───────────────────────────────────────────────────────────────────────

class ScraperApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Image Scraper")
        self.geometry("820x680")
        self.minsize(640, 560)
        self.resizable(True, True)
        self._stop_flag = False
        self._build_ui()

    # ── UI construction ───────────────────────────────────────────────────────

    def _build_ui(self):
        # Header
        header = ctk.CTkFrame(self, corner_radius=0, fg_color="#1a1a2e")
        header.pack(fill="x")
        ctk.CTkLabel(
            header, text="  Image Scraper",
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color="#4fc3f7",
        ).pack(side="left", padx=20, pady=14)
        ctk.CTkLabel(
            header, text="jpg · png · gif",
            font=ctk.CTkFont(size=12),
            text_color="#546e7a",
        ).pack(side="left")

        # Main card
        card = ctk.CTkFrame(self, corner_radius=12)
        card.pack(fill="both", expand=True, padx=20, pady=16)
        card.columnconfigure(1, weight=1)

        row = 0

        # URL
        ctk.CTkLabel(card, text="URL", font=ctk.CTkFont(weight="bold")).grid(
            row=row, column=0, sticky="w", padx=(16, 8), pady=(18, 6)
        )
        self.url_entry = ctk.CTkEntry(
            card, placeholder_text="https://example.com/gallery",
            height=38, corner_radius=8,
        )
        self.url_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(0, 16), pady=(18, 6))
        row += 1

        # Destination
        ctk.CTkLabel(card, text="Save to", font=ctk.CTkFont(weight="bold")).grid(
            row=row, column=0, sticky="w", padx=(16, 8), pady=6
        )
        self.dest_entry = ctk.CTkEntry(
            card, placeholder_text="Choose destination folder…",
            height=38, corner_radius=8,
        )
        self.dest_entry.grid(row=row, column=1, sticky="ew", padx=(0, 8), pady=6)
        ctk.CTkButton(
            card, text="Browse", width=90, height=38, corner_radius=8,
            command=self._browse,
        ).grid(row=row, column=2, padx=(0, 16), pady=6)
        row += 1

        # ── Optimisation panel ────────────────────────────────────────────────
        opt_frame = ctk.CTkFrame(card, corner_radius=10, fg_color="#1e2a38")
        opt_frame.grid(row=row, column=0, columnspan=3, sticky="ew", padx=16, pady=(6, 4))
        opt_frame.columnconfigure((1, 3), weight=1)
        row += 1

        # Toggle
        self.optimize_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            opt_frame, text="Optimise downloaded images",
            font=ctk.CTkFont(weight="bold"),
            variable=self.optimize_var,
            command=self._toggle_opt,
        ).grid(row=0, column=0, columnspan=4, sticky="w", padx=14, pady=(10, 6))

        # JPEG quality
        ctk.CTkLabel(opt_frame, text="JPEG quality").grid(
            row=1, column=0, sticky="w", padx=(14, 6), pady=4
        )
        self.quality_var = ctk.IntVar(value=82)
        self.quality_slider = ctk.CTkSlider(
            opt_frame, from_=10, to=100, number_of_steps=90,
            variable=self.quality_var, width=180,
            command=lambda v: self.quality_label.configure(text=f"{int(v)}"),
        )
        self.quality_slider.grid(row=1, column=1, sticky="ew", padx=(0, 4), pady=4)
        self.quality_label = ctk.CTkLabel(opt_frame, text="82", width=30)
        self.quality_label.grid(row=1, column=2, sticky="w", pady=4)

        # Max dimensions
        ctk.CTkLabel(opt_frame, text="Max size (px)").grid(
            row=1, column=3, sticky="e", padx=(16, 6), pady=4
        )
        dim_row = ctk.CTkFrame(opt_frame, fg_color="transparent")
        dim_row.grid(row=1, column=4, sticky="w", padx=(0, 14), pady=4)
        self.max_w_entry = ctk.CTkEntry(dim_row, placeholder_text="W", width=64, height=30)
        self.max_w_entry.pack(side="left", padx=(0, 4))
        ctk.CTkLabel(dim_row, text="×").pack(side="left")
        self.max_h_entry = ctk.CTkEntry(dim_row, placeholder_text="H", width=64, height=30)
        self.max_h_entry.pack(side="left", padx=(4, 0))

        # Strip metadata / convert format options
        extra_row = ctk.CTkFrame(opt_frame, fg_color="transparent")
        extra_row.grid(row=2, column=0, columnspan=5, sticky="w", padx=14, pady=(0, 10))
        self.strip_meta_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            extra_row, text="Strip EXIF metadata",
            variable=self.strip_meta_var,
        ).pack(side="left", padx=(0, 20))
        self.png_optimize_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            extra_row, text="Optimise PNG compression",
            variable=self.png_optimize_var,
        ).pack(side="left")

        # Collect widgets to enable/disable with the toggle
        self._opt_widgets = [
            self.quality_slider, self.quality_label,
            self.max_w_entry, self.max_h_entry,
        ]

        # ── General options ───────────────────────────────────────────────────
        gen_opts = ctk.CTkFrame(card, fg_color="transparent")
        gen_opts.grid(row=row, column=0, columnspan=3, sticky="w", padx=16, pady=(4, 6))
        row += 1
        self.skip_existing_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(gen_opts, text="Skip already-downloaded files",
                        variable=self.skip_existing_var).pack(side="left")

        # Action buttons
        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.grid(row=row, column=0, columnspan=3, pady=(0, 10))
        row += 1
        self.start_btn = ctk.CTkButton(
            btn_row, text="Start Scraping", width=160, height=40,
            corner_radius=10, font=ctk.CTkFont(size=14, weight="bold"),
            fg_color="#0288d1", hover_color="#0277bd",
            command=self._start,
        )
        self.start_btn.pack(side="left", padx=8)
        self.stop_btn = ctk.CTkButton(
            btn_row, text="Stop", width=100, height=40,
            corner_radius=10, fg_color="#c62828", hover_color="#b71c1c",
            state="disabled", command=self._stop,
        )
        self.stop_btn.pack(side="left", padx=8)

        # Progress
        self.progress = ctk.CTkProgressBar(card, height=10, corner_radius=5)
        self.progress.set(0)
        self.progress.grid(row=row, column=0, columnspan=3, sticky="ew", padx=16, pady=(0, 4))
        row += 1

        self.status_label = ctk.CTkLabel(card, text="Ready", text_color="#78909c",
                                         font=ctk.CTkFont(size=12))
        self.status_label.grid(row=row, column=0, columnspan=3, pady=(0, 6))
        row += 1

        # Log
        self.log = ctk.CTkTextbox(
            card, height=180, corner_radius=8,
            font=ctk.CTkFont(family="Consolas", size=12),
        )
        self.log.grid(row=row, column=0, columnspan=3, sticky="nsew", padx=16, pady=(0, 16))
        card.rowconfigure(row, weight=1)

    def _toggle_opt(self):
        state = "normal" if self.optimize_var.get() else "disabled"
        for w in self._opt_widgets:
            w.configure(state=state)

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _browse(self):
        folder = filedialog.askdirectory(title="Select destination folder")
        if folder:
            self.dest_entry.delete(0, "end")
            self.dest_entry.insert(0, folder)

    def _log(self, msg: str):
        self.log.configure(state="normal")
        self.log.insert("end", msg + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _set_status(self, msg: str):
        self.status_label.configure(text=msg)

    def _parse_int(self, entry: ctk.CTkEntry, default: int = 0) -> int:
        try:
            v = int(entry.get().strip())
            return v if v > 0 else default
        except ValueError:
            return default

    # ── Run logic ─────────────────────────────────────────────────────────────

    def _start(self):
        url = self.url_entry.get().strip()
        dest = self.dest_entry.get().strip()
        if not url:
            messagebox.showwarning("Missing URL", "Please enter a URL to scrape.")
            return
        if not dest:
            messagebox.showwarning("Missing folder", "Please choose a destination folder.")
            return

        dest_path = Path(dest)
        dest_path.mkdir(parents=True, exist_ok=True)

        opts = {
            "optimize": self.optimize_var.get(),
            "jpeg_quality": self.quality_var.get(),
            "max_width": self._parse_int(self.max_w_entry),
            "max_height": self._parse_int(self.max_h_entry),
        }

        self._stop_flag = False
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.progress.set(0)
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

        threading.Thread(target=self._run, args=(url, dest_path, opts), daemon=True).start()

    def _stop(self):
        self._stop_flag = True
        self._set_status("Stopping…")

    def _run(self, url: str, dest_path: Path, opts: dict):
        try:
            self._set_status("Fetching page…")
            self._log(f"Scanning: {url}")
            image_urls = extract_image_urls(url)
            total = len(image_urls)

            if total == 0:
                self._log("No images found on that page.")
                self._set_status("Done — no images found.")
                return

            mode = "with optimisation" if opts["optimize"] else "as-is"
            self._log(f"Found {total} image(s). Downloading {mode}…")
            if opts["optimize"]:
                parts = [f"JPEG q={opts['jpeg_quality']}"]
                if opts["max_width"] or opts["max_height"]:
                    parts.append(f"max {opts['max_width'] or '∞'}×{opts['max_height'] or '∞'} px")
                self._log(f"  Settings: {', '.join(parts)}")

            ok = fail = skip = 0

            for i, img_url in enumerate(image_urls, 1):
                if self._stop_flag:
                    self._log("Stopped by user.")
                    break

                raw_name = re.sub(
                    r"[^\w.\-]", "_",
                    Path(urllib.parse.urlparse(img_url).path).name
                )
                dest_file = dest_path / raw_name

                if self.skip_existing_var.get() and dest_file.exists():
                    self._log(f"  skip   {raw_name}")
                    skip += 1
                else:
                    success, filename, note = download_and_save(
                        img_url, dest_path,
                        opts["optimize"], opts["jpeg_quality"],
                        opts["max_width"], opts["max_height"],
                    )
                    if success:
                        self._log(f"  ok     {filename}  [{note}]")
                        ok += 1
                    else:
                        self._log(f"  fail   {img_url}  →  {note}")
                        fail += 1

                self.progress.set(i / total)
                self._set_status(f"{i}/{total}  —  {ok} ok · {fail} failed · {skip} skipped")

            summary = f"Done: {ok} downloaded, {fail} failed, {skip} skipped."
            self._log(f"\n{summary}")
            self._set_status(summary)

        except Exception as exc:
            self._log(f"Error: {exc}")
            self._set_status(f"Error: {exc}")
        finally:
            self.start_btn.configure(state="normal")
            self.stop_btn.configure(state="disabled")
            if not self._stop_flag:
                self.progress.set(1)


if __name__ == "__main__":
    app = ScraperApp()
    app.mainloop()
