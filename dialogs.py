"""The computer's own file and folder windows, on Mac, Windows and Linux.

A web page is never told which folder a file came from. Asking through the
system's window instead lets Tax PDF Redactor save the result beside the original.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import redactor

FILE_PROMPT = "Choose the tax return to redact"
FOLDER_PROMPT = "Choose where to save the redacted file"

BLOCKED = {
    "darwin": "macOS blocked access to that folder. Open System Settings, Privacy & Security, "
              "Files and Folders, allow it for Terminal, then try again",
    "win32": "Windows did not allow access to that folder or file. Close the file if it is open in another "
             "program, or choose another folder",
}.get(sys.platform, "you do not have permission to use that folder or file")


def _mac(kind: str) -> list[str]:
    script = (f'POSIX path of (choose file with prompt "{FILE_PROMPT}" of type {{"com.adobe.pdf"}})'
              if kind == "file" else f'POSIX path of (choose folder with prompt "{FOLDER_PROMPT}")')
    return ["/usr/bin/osascript", "-e", "activate", "-e", script]


def _windows(kind: str) -> list[str]:
    if kind == "file":
        dialog = ("$d = New-Object System.Windows.Forms.OpenFileDialog; "
                  f"$d.Title = '{FILE_PROMPT}'; $d.Filter = 'PDF files (*.pdf)|*.pdf'; $field = 'FileName'; ")
    else:
        dialog = ("$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                  f"$d.Description = '{FOLDER_PROMPT}'; $field = 'SelectedPath'; ")
    script = ("$ErrorActionPreference = 'Stop'; Add-Type -AssemblyName System.Windows.Forms; "
              "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false; "
              + dialog +
              # An invisible always-on-top owner keeps the window from opening behind the browser.
              "$owner = New-Object System.Windows.Forms.Form -Property @{TopMost = $true; ShowInTaskbar = $false}; "
              "if ($d.ShowDialog($owner) -eq 'OK') { [Console]::Out.Write($d.$field) }")
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return [str(shell), "-NoProfile", "-NonInteractive", "-STA", "-Command", script]


def _linux(kind: str) -> list[str]:
    if tool := shutil.which("zenity"):
        extra = ["--file-filter=PDF files | *.pdf *.PDF"] if kind == "file" else ["--directory"]
        return [tool, "--file-selection", f"--title={FILE_PROMPT if kind == 'file' else FOLDER_PROMPT}", *extra]
    tool = shutil.which("kdialog") or "kdialog"
    if kind == "file":
        return [tool, "--title", FILE_PROMPT, "--getopenfilename", str(Path.home()), "PDF files (*.pdf *.PDF)"]
    return [tool, "--title", FOLDER_PROMPT, "--getexistingdirectory", str(Path.home())]


def available() -> bool:
    if sys.platform == "darwin":
        return Path("/usr/bin/osascript").exists()
    if sys.platform == "win32":
        return Path(_windows("file")[0]).exists()
    screen = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    return bool(screen and (shutil.which("zenity") or shutil.which("kdialog")))


def ask(kind: str) -> Path | None:
    """Ask for a "file" or a "folder". None if the person cancelled."""
    command = {"darwin": _mac, "win32": _windows}.get(sys.platform, _linux)(kind)
    try:
        res = subprocess.run(command, capture_output=True, timeout=600, **redactor.NO_WINDOW)
    except subprocess.TimeoutExpired:
        return None
    except OSError:
        res = None
    answer = res.stdout.decode("utf-8", "replace").strip("\r\n") if res else ""
    if res and res.returncode == 0:
        return Path(answer) if answer else None
    cancelled = res and ((sys.platform == "darwin" and b"-128" in res.stderr)
                         or (sys.platform not in {"darwin", "win32"} and res.returncode == 1))
    if cancelled:
        return None
    raise redactor.RedactionError("the file window could not be opened. Drop the PDF on the page instead")
