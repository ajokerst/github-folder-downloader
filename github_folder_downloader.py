"""Download one folder (or file) of a GitHub repository as a ZIP file."""
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import os
import re
import tempfile
import threading
import time
import zipfile
from urllib.parse import quote, unquote, urlsplit

import requests

API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"

# ── Helpers ──────────────────────────────────────────────────────────────────


class GitHubError(RuntimeError):
    """An error with a message that is safe to show to the user."""


def parse_github_url(url: str):
    """
    Accepts URLs in the forms:
      https://github.com/owner/repo                  (root of default branch)
      https://github.com/owner/repo.git
      https://github.com/owner/repo/tree/<ref>/path/to/folder
      https://github.com/owner/repo/blob/<ref>/path/to/file
    Returns (owner, repo, kind, rest) or None. kind is None, "tree" or "blob";
    rest is the list of decoded segments holding the ref followed by the path.
    A ref may itself contain "/", so it cannot be split off here.
    """
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or parts.netloc.lower() not in ("github.com", "www.github.com"):
        return None
    segs = [s for s in unquote(parts.path).split("/") if s]
    if len(segs) < 2:
        return None
    owner, repo = segs[0], segs[1]
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", s) and s not in (".", "..") for s in (owner, repo)):
        return None
    if len(segs) == 2:
        return owner, repo, None, []
    if segs[2] not in ("tree", "blob") or len(segs) < 4:
        return None
    rest = segs[3:]
    if any(s in (".", "..") for s in rest):
        return None
    return owner, repo, segs[2], rest


class GitHub:
    """Small GitHub client. `session` is anything with requests' get() (injected in tests)."""

    def __init__(self, token=None, session=None):
        if token and not re.fullmatch(r"[\x21-\x7e]+", token):
            # requests would quote a malformed header value, token included, in its error
            raise GitHubError("The token contains spaces or unusual characters. Paste it again.")
        self.token = token
        self.session = session or requests.Session()

    def _get(self, url, what):
        headers = {"Accept": "application/vnd.github+json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            r = self.session.get(url, headers=headers, timeout=30)
        except requests.RequestException as exc:
            raise GitHubError(f"Network error while fetching {what}: {type(exc).__name__}") from None
        if r.status_code == 200:
            return r
        if r.status_code == 401:
            raise GitHubError("GitHub rejected the token (401). Check that it is complete and not expired.")
        if r.status_code in (403, 429):
            h = r.headers
            if h.get("X-RateLimit-Remaining") == "0":
                reset = h.get("X-RateLimit-Reset")
                when = time.strftime(" after %H:%M", time.localtime(int(reset))) if reset else " later"
                hint = "" if self.token else " Adding a token raises the limit."
                raise GitHubError(f"GitHub rate limit reached. Try again{when}.{hint}")
            if r.status_code == 429 or h.get("Retry-After"):
                wait = h.get("Retry-After", "60")
                raise GitHubError(f"GitHub asked to slow down. Wait {wait} seconds and try again.")
            raise GitHubError(
                f"Access denied (403) to {what}. " + (
                    "The token may lack 'Contents: read' access, or the organisation may require "
                    "SSO authorisation for it." if self.token else "A private repository needs a token."))
        if r.status_code == 404:
            hint = ("Check the URL, and that the token can read this repository." if self.token else
                    "Check the URL. A private repository needs a token.")
            raise GitHubError(f"Not found (404): {what}. {hint}")
        raise GitHubError(f"GitHub returned HTTP {r.status_code} for {what}.")

    def api(self, path, what):
        return self._get(f"{API}{path}", what).json()

    def raw(self, owner, repo, commit, path):
        url = f"{RAW}/{owner}/{repo}/{commit}/{quote(path, safe='/')}"
        return self._get(url, path).content


def get_default_branch(gh, owner, repo):
    return gh.api(f"/repos/{owner}/{repo}", f"repository {owner}/{repo}")["default_branch"]


def resolve_ref(gh, owner, repo, rest):
    """
    Split `rest` into (ref, path) by asking GitHub which leading segments are a
    real branch or tag. Returns (ref_for_api, display_name, path).
    """
    for space in ("heads", "tags"):
        found = gh.api(f"/repos/{owner}/{repo}/git/matching-refs/{space}/{quote(rest[0], safe='')}",
                       f"repository {owner}/{repo}")
        names = {item["ref"][len(f"refs/{space}/"):] for item in found}
        for n in range(len(rest), 0, -1):
            name = "/".join(rest[:n])
            if name in names:
                return f"{space}/{name}", name, "/".join(rest[n:])
    if re.fullmatch(r"[0-9a-fA-F]{7,40}|HEAD", rest[0]):
        return rest[0], rest[0], "/".join(rest[1:])
    raise GitHubError(f"No branch or tag in {owner}/{repo} matches '{'/'.join(rest)}'.")


def resolve_commit(gh, owner, repo, ref, name):
    """Returns (commit_sha, tree_sha), so every file comes from the same snapshot."""
    data = gh.api(f"/repos/{owner}/{repo}/commits/{quote(ref, safe='/')}", f"ref '{name}'")
    return data["sha"], data["commit"]["tree"]["sha"]


def list_files(gh, owner, repo, tree_sha, path):
    """
    Returns [(repo_path, name_in_zip)] for the folder or file at `path`.
    "docs" matches docs/... only, never docs-old/...
    """
    base = f"/repos/{owner}/{repo}/git/trees/"
    what = f"file tree of {owner}/{repo}"
    data = gh.api(f"{base}{tree_sha}?recursive=1", what)
    if data.get("truncated"):
        # Very large repository: walk down to the folder, then list just that subtree.
        sha, walked = tree_sha, []
        for seg in path.split("/") if path else []:
            level = gh.api(f"{base}{sha}", what)
            entry = next((e for e in level["tree"] if e["path"] == seg), None)
            if entry is None:
                raise GitHubError(f"'{path}' does not exist in this ref.")
            walked.append(seg)
            if entry["type"] == "blob" and "/".join(walked) == path:
                return [(path, seg)]
            sha = entry["sha"]
        data = gh.api(f"{base}{sha}?recursive=1", what)
        if data.get("truncated"):
            raise GitHubError("This folder is too large for GitHub to list. Choose a smaller sub-folder.")
        lead = f"{path}/" if path else ""
        return [(lead + e["path"], e["path"]) for e in data["tree"] if e["type"] == "blob"]

    blobs = [e["path"] for e in data["tree"] if e["type"] == "blob"]
    if path in blobs:
        return [(path, path.rsplit("/", 1)[-1])]
    prefix = f"{path}/" if path else ""
    return [(p, p[len(prefix):]) for p in blobs if p.startswith(prefix)]


def download_folder_as_zip(gh, owner, repo, commit, files, save_path, progress_cb=None):
    """
    Writes `files` into `save_path`. The ZIP is built in a temporary file and
    moved into place only when complete: a failure leaves no partial ZIP and
    does not damage an existing file.
    """
    for _, arc_name in files:
        if ".." in arc_name.replace("\\", "/").split("/"):
            raise GitHubError(f"Refusing unsafe file name in repository: {arc_name!r}")
    folder = os.path.dirname(os.path.abspath(save_path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".part", dir=folder)
    try:
        with os.fdopen(fd, "wb") as fh, zipfile.ZipFile(fh, "w", zipfile.ZIP_DEFLATED) as zf:
            for i, (repo_path, arc_name) in enumerate(files, 1):
                if progress_cb:
                    progress_cb(i, len(files), repo_path)
                zf.writestr(arc_name, gh.raw(owner, repo, commit, repo_path))
        os.replace(tmp, save_path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def download(url, save_path, token=None, session=None, status_cb=None, progress_cb=None):
    """The whole operation, independent of the GUI. Returns the number of files."""
    status = status_cb or (lambda _msg: None)
    parsed = parse_github_url(url)
    if not parsed:
        raise GitHubError("Could not parse the URL.\nExpected: https://github.com/owner/repo/tree/branch/path")
    owner, repo, kind, rest = parsed
    gh = GitHub(token, session)
    if kind is None:
        status("Detecting default branch…")
        name = get_default_branch(gh, owner, repo)
        ref, path = f"heads/{name}", ""
    else:
        status("Finding the branch or tag…")
        ref, name, path = resolve_ref(gh, owner, repo, rest)
    commit, tree_sha = resolve_commit(gh, owner, repo, ref, name)
    status(f"Fetching file tree for '{path or '(root)'}'…")
    files = list_files(gh, owner, repo, tree_sha, path)
    if not files:
        raise GitHubError(
            f"No files found under '{path or '(root)'}' on '{name}'.\n"
            "Check the URL and make sure the folder exists.")
    download_folder_as_zip(gh, owner, repo, commit, files, save_path, progress_cb)
    return len(files)


# ── GUI ───────────────────────────────────────────────────────────────────────

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("GitHub Folder Downloader")
        self.resizable(False, False)
        self._build_ui()
        self._center()

    def _center(self):
        self.update_idletasks()
        w, h = self.winfo_width(), self.winfo_height()
        x = (self.winfo_screenwidth()  - w) // 2
        y = (self.winfo_screenheight() - h) // 2
        self.geometry(f"+{x}+{y}")

    def _build_ui(self):
        PAD = {"padx": 14, "pady": 6}

        # ── Title ──
        tk.Label(self, text="GitHub Folder Downloader",
                 font=("Segoe UI", 15, "bold")).grid(
            row=0, column=0, columnspan=3, pady=(18, 4))

        tk.Label(self, text="Paste a GitHub folder URL and save it as a ZIP file.",
                 font=("Segoe UI", 9), fg="#555").grid(
            row=1, column=0, columnspan=3, pady=(0, 12))

        # ── URL ──
        tk.Label(self, text="GitHub URL:", font=("Segoe UI", 10, "bold"),
                 anchor="w").grid(row=2, column=0, sticky="w", **PAD)

        self.url_var = tk.StringVar()
        url_entry = tk.Entry(self, textvariable=self.url_var,
                             width=60, font=("Segoe UI", 10))
        url_entry.grid(row=2, column=1, columnspan=2, sticky="ew", **PAD)
        url_entry.focus()

        # ── Token (optional) ──
        tk.Label(self, text="Token (optional):", font=("Segoe UI", 10),
                 anchor="w").grid(row=3, column=0, sticky="w", **PAD)

        self.token_var = tk.StringVar()
        tk.Entry(self, textvariable=self.token_var, show="•",
                 width=40, font=("Segoe UI", 10)).grid(
            row=3, column=1, columnspan=2, sticky="w", **PAD)

        tk.Label(self, text="(needed for private repos or to avoid rate limits)",
                 font=("Segoe UI", 8), fg="#777").grid(
            row=4, column=1, columnspan=2, sticky="w", padx=14, pady=(0, 8))

        # ── Save path ──
        tk.Label(self, text="Save as:", font=("Segoe UI", 10, "bold"),
                 anchor="w").grid(row=5, column=0, sticky="w", **PAD)

        self.save_var = tk.StringVar(value=os.path.join(os.path.expanduser("~"),
                                                         "Downloads", "folder.zip"))
        tk.Entry(self, textvariable=self.save_var,
                 width=50, font=("Segoe UI", 10)).grid(
            row=5, column=1, sticky="ew", **PAD)

        tk.Button(self, text="Browse…", command=self._browse,
                  font=("Segoe UI", 9), cursor="hand2").grid(
            row=5, column=2, padx=(0, 14), pady=6)

        # ── Progress ──
        self.status_var = tk.StringVar(value="Ready.")
        tk.Label(self, textvariable=self.status_var,
                 font=("Segoe UI", 9), fg="#333", anchor="w",
                 width=62).grid(row=6, column=0, columnspan=3,
                                padx=14, pady=(10, 2), sticky="w")

        self.progress = ttk.Progressbar(self, length=480, mode="determinate")
        self.progress.grid(row=7, column=0, columnspan=3,
                           padx=14, pady=(0, 10), sticky="ew")

        # ── Download button ──
        self.dl_btn = tk.Button(
            self, text="⬇  Download ZIP",
            command=self._start_download,
            font=("Segoe UI", 11, "bold"),
            bg="#238636", fg="white",
            activebackground="#2ea043", activeforeground="white",
            relief="flat", cursor="hand2",
            padx=20, pady=8
        )
        self.dl_btn.grid(row=8, column=0, columnspan=3, pady=(4, 20))

    # ── Actions ──────────────────────────────────────────────────────────────

    _confirmed_path = None

    def _browse(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".zip",
            filetypes=[("ZIP archive", "*.zip")],
            initialfile="folder.zip",
            title="Save ZIP as…"
        )
        if path:
            self._confirmed_path = path
            self.save_var.set(path)

    def _start_download(self):
        url   = self.url_var.get().strip()
        token = self.token_var.get().strip() or None
        save  = self.save_var.get().strip()

        if not url:
            messagebox.showwarning("Missing URL", "Please paste a GitHub folder URL.")
            return
        if not save:
            messagebox.showwarning("Missing path", "Please choose a save location.")
            return
        if os.path.isdir(save):
            messagebox.showwarning("That is a folder", "Enter a file name ending in .zip.")
            return
        # the Save dialog has already asked about files picked with Browse
        if os.path.exists(save) and save != self._confirmed_path:
            if not messagebox.askyesno("Replace file?", f"{save}\nalready exists. Replace it?"):
                return

        self.dl_btn.config(state="disabled")
        self.progress["value"] = 0
        self.status_var.set("Parsing URL…")
        threading.Thread(
            target=self._download_thread,
            args=(url, token, save),
            daemon=True
        ).start()

    def _download_thread(self, url, token, save_path):
        # Worker thread: every widget update is handed to the main loop with after().
        def on_progress(current, total, file_path):
            pct = int((current - 1) / total * 100)
            self._set_status(f"Downloading {current}/{total}: {os.path.basename(file_path)}")
            self.after(0, lambda: self.progress.configure(value=pct))

        try:
            download(url, save_path, token, status_cb=self._set_status, progress_cb=on_progress)
            self._set_status(f"✅  Saved to: {save_path}")
            self.after(0, lambda: self.progress.configure(value=100))
            self.after(0, lambda: messagebox.showinfo(
                "Done!",
                f"ZIP saved to:\n{save_path}"
            ))

        except Exception as e:
            # Copy the text now: Python unbinds `e` when this block ends.
            msg = str(e)
            if token:
                msg = msg.replace(token, "***")
            self._set_status(f"❌  Error: {msg}")
            self.after(0, lambda: messagebox.showerror("Error", msg))

        finally:
            self.after(0, lambda: self.dl_btn.config(state="normal"))

    def _set_status(self, msg):
        self.after(0, lambda: self.status_var.set(msg))


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    App().mainloop()
