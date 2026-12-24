# GitHub Folder Downloader

A small desktop app that saves one folder (or one file) of a GitHub repository as a ZIP, without cloning the whole repository. It is for anyone who wants part of a repository and does not want to use Git.

![The window while it downloads a folder](docs/screenshots/window.png)

## Requirements

- Python 3.9 or newer with Tkinter.
- The `requests` package.
- Internet access to `api.github.com` and `raw.githubusercontent.com`.

## Install on Windows

1. Open https://www.python.org/downloads/ and click the download button for Python.
2. Run the installer, tick **Add python.exe to PATH**, click **Install Now**.
3. On this repository's page click **Code**, then **Download ZIP**.
4. In File Explorer right-click the ZIP, click **Extract All**, click **Extract**.
5. Open the extracted folder, click the address bar, type `cmd`, press Enter.
6. Type `py -m pip install -r requirements.txt` and press Enter.

On macOS or Linux, run `python3 -m pip install -r requirements.txt` in the folder. Some Linux systems need Tkinter installed separately (`sudo apt install python3-tk` on Debian or Ubuntu) and a virtual environment for pip (`python3 -m venv .venv && . .venv/bin/activate`).

## Use

1. In the same command window type `py github_folder_downloader.py` (macOS/Linux: `python3 github_folder_downloader.py`) and press Enter.
2. In your browser open the folder on GitHub and copy the address.
3. Paste it into **GitHub URL**.
4. For a private repository, paste a token into **Token (optional)** (see below).
5. Click **Browse...**, choose where to save, type a file name, click **Save**.
6. Click **Download ZIP**.
7. Wait for the "Done!" message.

Accepted addresses:

- `https://github.com/owner/repo` (whole default branch)
- `https://github.com/owner/repo.git`
- `https://github.com/owner/repo/tree/branch/folder` (branches and tags containing `/` work)
- `https://github.com/owner/repo/blob/branch/file.ext` (ZIP with that one file)

## Creating a token

1. On GitHub click your picture, then **Settings**.
2. Click **Developer settings** at the bottom of the left menu.
3. Click **Personal access tokens**, then **Fine-grained tokens**, then **Generate new token**.
4. Type a name and pick an expiry.
5. Under **Repository access** choose **Only select repositories** and select the repository.
6. Under **Permissions**, **Repository permissions**, set **Contents** to **Read-only**.
7. Click **Generate token** and copy it.

The token is kept in memory only. It is not saved or logged.

## Fields

| Field | Meaning |
|---|---|
| GitHub URL | What to download |
| Token (optional) | Needed for private repositories; raises the rate limit |
| Save as | ZIP path. Defaults to `folder.zip` in your Downloads folder |

## Permissions

Public repositories need none. Private ones need a token with read access to contents.

## What it writes

Only the ZIP you name. It is built in a temporary `.part` file in the same folder and renamed when complete, so a failed download leaves no partial ZIP and does not damage an existing one. Nothing on GitHub is changed.

## Known limitations

- Each file is a separate request, so large folders are slow.
- Git LFS files are saved as their small pointer files.
- Submodules are not included. Symbolic links are saved as files containing the link target.
- Unix executable permissions are not kept.
- Files are unpacked as named in the repository; some names are not valid on Windows.
- GitHub Enterprise Server addresses are not supported.
- A commit address works with the full or short hash. A folder URL is read with `/` separating names.
- Tested with a simulated GitHub only, not against the live service.

## Troubleshooting

| Message | What to do |
|---|---|
| "Could not parse the URL" | Copy a `tree` or `blob` address from the browser. |
| "Not found (404)" | Check the address. Add a token for a private repository. |
| "rate limit reached" | Wait until the time shown or add a token. |
| "Access denied (403)" | Give the token Contents read access; authorise it for SSO if your organisation requires that. |
| "No module named 'requests'" | Run the pip command above. |
| "No module named 'tkinter'" | Install Tkinter (Linux), or re-run the Python installer and include Tcl/Tk. |

## Tests

`python -m unittest discover -s tests`

## License

MIT. See `LICENSE`.
