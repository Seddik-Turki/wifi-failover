"""Desktop front end for the range downloader."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
import tkinter as tk
from tkinter import filedialog, ttk
from urllib.parse import urlsplit

from download import download


def main():
    win = tk.Tk()
    win.title("Merge Download")
    win.configure(bg="#101927", padx=24, pady=20)
    win.columnconfigure(0, weight=1)

    def label(value):
        item = tk.Label(win, text=value, bg="#101927", fg="#ddedf8", anchor="w",
                        wraplength=540, justify="left", font=("Segoe UI", 11))
        item.grid(sticky="ew", pady=6)
        return item

    def field(title):
        label(title)
        entry = tk.Entry(win, width=68, font=("Segoe UI", 11), bg="#243549",
                         insertbackground="white", fg="white", relief="flat")
        entry.grid(sticky="ew", ipady=6)
        return entry

    url = field("Direct HTTPS file URL")
    sha = field("Expected SHA-256 from the publisher (optional)")
    label("Uses each phone's allowance. The server must support byte ranges and a strong ETag.")
    executor = ThreadPoolExecutor(1)
    cancel = Event()

    def stop():
        cancel.set()
        status.config(text="Cancelling after pending network reads…")

    def poll(job):
        if not job.done():
            win.after(250, poll, job)
            return
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        button.config(state="normal")
        cancel_button.config(state="disabled")
        try:
            status.config(text="Saved · SHA-256\n"+job.result())
        except Exception as exc:
            status.config(text="Could not save file. "+str(exc))

    def start():
        address = url.get().strip()
        try:
            target = urlsplit(address)
            if target.scheme != "https" or not target.hostname:
                raise ValueError()
        except ValueError:
            status.config(text="Enter a direct HTTPS URL.")
            return
        path = filedialog.asksaveasfilename(initialfile=Path(target.path).name or "download.bin")
        if not path:
            return
        if Path(path).exists():
            status.config(text="Choose a new filename. Existing files are preserved.")
            return
        button.config(state="disabled")
        cancel.clear()
        cancel_button.config(state="normal")
        win.protocol("WM_DELETE_WINDOW", stop)
        status.config(text="Downloading… See Merge Dashboard for live traffic.")
        poll(executor.submit(download,address,path,sha256=sha.get().strip(),cancel=cancel))

    button = ttk.Button(win, text="Save with multiple connections…", command=start)
    button.grid(sticky="w", pady=8)
    cancel_button = ttk.Button(win, text="Cancel transfer", command=stop, state="disabled")
    cancel_button.grid(sticky="w")
    status = label("")
    url.focus_set()
    win.mainloop()


if __name__ == "__main__":
    main()
