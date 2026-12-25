"""The Tax PDF Redactor window: pick a PDF, check the list, review the redacted result.

Everything stays on this computer. The server only answers this machine, only
with a secret made fresh at each start, and keeps documents in memory. Nothing
is saved until you press the save button in the page. The redacted PDF then
goes in the folder the original came from.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import hmac
import json
import os
import secrets
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import pymupdf

import dialogs
import launch
import redactor

MAX_PDF = 300 * 1024 * 1024
PAGE = Path(__file__).resolve().parent / "ui.html"
NATIVE = dialogs.available()


class Stopped(Exception):
    """The person asked to stop the work in progress."""


class Session:
    """The one document being worked on. One job runs at a time."""

    def __init__(self):
        self.lock = threading.Lock()
        self.busy = False
        self.job = ""  # changes with every job, so a window can stop only the work it started
        self.reset()

    def reset(self):
        redactor.norm.cache_clear()  # these remember words of the last return
        redactor.cleaned.cache_clear()
        self.phase, self.message, self.error, self.locked = "empty", "", "", False
        self.name, self.raw = "", b""
        self.src = self.pages = self.draft = None
        self.result, self.images, self.save_name, self.sizes = None, [], "", []
        self.doc = ""  # changes with every document, so an old window cannot act on a new one
        self.outputs: dict[str, Path] = {}  # what we saved, and may replace
        self.folder: Path | None = None  # where the original is, when we know
        self.saved, self.cancelled = "", False
        self.last = None  # the list and boxes as last sent, so a page refresh loses nothing
        self.originals: list[bytes] = []  # pictures of the pages as they are, to show beside the list
        self.rows, self.shapes = [], []
        self.applied = None  # the list and boxes the current result was made with
        self.progress = None  # pages finished and pages to do
        self.stopping = self.closing = False

    def start(self, job, *args) -> bool:
        with self.lock:
            if self.busy:
                return False
            self.busy, self.error, self.locked, self.message = True, "", False, "Starting"
            self.job = secrets.token_hex(8)
            self.saved, self.cancelled = "", False
            self.progress, self.stopping, self.closing = None, False, False
        threading.Thread(target=self._run, args=(job, *args), daemon=True).start()
        return True

    def _run(self, job, *args):
        try:
            job(*args)
        except Stopped:
            self.cancelled = True
        except redactor.NeedsPassword as e:
            self.locked, self.error = True, str(e)
        except redactor.RedactionError as e:
            self.error = str(e)
        except PermissionError:
            self.error = dialogs.BLOCKED
        except Exception as e:  # never show details that could hold private text
            self.error = f"unexpected problem ({type(e).__name__})"
        finally:
            with self.lock:
                if self.closing or self.stopping and not self.draft:
                    self.reset()
                    self.cancelled = True
                self.busy = False

    def stop(self, close: bool = False, job: str | None = None) -> bool:
        """Stop after the page in hand. With `close`, forget the document too."""
        with self.lock:
            if not close and job != self.job:
                return False
            if self.busy:
                self.stopping, self.closing = True, self.closing or close
                self.message, self.progress = "Closing" if self.closing else "Stopping", None
            elif close:
                self.reset()
            return True

    def log(self, text):
        if self.stopping:
            raise Stopped
        self.message, self.progress = text.strip().rstrip(".").capitalize(), None

    def step(self, done: int, total: int):
        if self.stopping:
            raise Stopped
        self.progress = [done, total]

    def pick(self):
        self.message = "Choose your PDF in the window that opened"
        path = dialogs.ask("file")
        if path is None:
            self.cancelled = True
            return
        self.open(path.read_bytes(), path.name, path.parent)

    def open(self, data: bytes, name: str, folder: Path | None = None):
        with self.lock:  # a close that arrives now must not be forgotten by the reset
            if self.stopping:
                raise Stopped
            self.reset()
        self.raw, self.name, self.folder, self.doc = data, name, folder, secrets.token_hex(8)
        self.read("")

    def read(self, password: str):
        self.src, self.pages = redactor.read_document(self.raw, password, self.log, self.step)
        self.raw = b""
        draft = redactor.make_draft([self.pages])
        self.log("Drawing the pages")
        pictures = []
        for n, page in enumerate(self.src.doc):
            pictures.append(page.get_pixmap(dpi=round(self.src.dpi(n, 150)), alpha=False).tobytes("jpeg", jpg_quality=75))
            self.step(len(pictures), len(self.pages))
        self.originals, self.shapes = pictures, [page.rect for page in self.src.doc]
        self.rows = [[r for words in (p.native, p.ocr) for r in redactor.make_rows(words)] for p in self.pages]
        self.draft = draft
        self.phase = "list"

    def save(self, what: str):
        if self.folder is None:
            self.message = "Choose a folder in the window that opened"
            self.folder = dialogs.ask("folder")
            if self.folder is None:
                self.cancelled = True
                return
        self.message = "Saving"
        dest = self.folder / self.save_name
        data = self.result.data
        if what == "report":
            dest = dest.with_name(dest.stem + "_report.txt")
            data = redactor.report_text(self.save_name, self.result).encode()
        # Replace only what this window saved. Anything else there may be another person's.
        wanted, mine = dest, self.outputs.get(what)
        replaced = bool(mine and mine.parent == dest.parent and mine.stem.startswith(dest.stem))
        try:
            if replaced:
                redactor.write_private(dest := mine, data)
            else:
                dest = redactor.write_new(dest, data)
            self.outputs[what] = dest
        except PermissionError:
            raise
        except OSError as e:
            self.folder = None
            raise redactor.RedactionError(f"the file could not be saved there ({e.strerror}). Press save again "
                                   "to choose another folder") from None
        self.saved = f"{'Replaced' if replaced else 'Saved'} {dest}"
        if dest.name != wanted.name:
            self.saved += f". An earlier {wanted.name} was already there and was kept, so take care to use the new one"

    def redact(self, profile, keep, ssn, boxes):
        # The last result stays as it is until this one is complete.
        sent = self.last
        rects = {n: [pymupdf.Rect(b[0] * r.width, b[1] * r.height, b[2] * r.width, b[3] * r.height)
                     for b in areas]
                 for n, areas in boxes.items() for r in [self.src.doc[n].rect]}
        result = redactor.redact_document(self.src, self.pages, profile, keep, ssn, rects, self.log, self.step)
        self.log("Drawing the pages")
        images = []
        with pymupdf.open(stream=result.data) as done:
            for p in done:
                images.append(p.get_pixmap(dpi=170).tobytes("jpeg", jpg_quality=80))
                self.step(len(images), len(done))
            self.sizes = [[p.rect.width, p.rect.height] for p in done]
        self.images, self.applied = images, sent
        self.save_name = redactor.redacted_name(Path(self.name).stem, profile)
        self.result, self.phase = result, "result"

    def spot(self, n: int, r) -> list[float]:
        """An area as page number and fractions of the page."""
        w, h = self.shapes[n].width, self.shapes[n].height
        return [n + 1, *(round(v, 4) for v in (r.x0 / w, r.y0 / h, r.x1 / w, r.y1 / h))]

    def places(self, entries: list[dict]) -> list[list[list[float]]]:
        out = []
        for e in entries:
            person = redactor.Person(str(e["name"]), "", True, e.get("entity") is True) if "name" in e else None
            out.append([self.spot(n, r) for n, rows in enumerate(self.rows)
                        for r in redactor.places(rows, person, str(e.get("text", "")))])
        return out

    def state(self) -> dict:
        out = {"phase": self.phase, "busy": self.busy, "message": self.message,
               "error": self.error, "locked": self.locked, "name": self.name, "doc": self.doc,
               "native": NATIVE, "version": redactor.__version__, "saved": self.saved, "cancelled": self.cancelled,
               "progress": self.progress, "job": self.job}
        if self.busy:
            return out
        out["last"], out["applied"] = self.last, self.applied
        if self.draft:
            d = self.draft
            people = [vars(p) for p in redactor.draft_people(d)]
            out["draft"] = {
                "people": people, "streets": d.streets, "orgs": d.orgs,
                "warning": redactor.draft_warning(d), "pages": len(self.pages),
                "unread": [n for n, p in enumerate(self.pages, 1) if p.withheld],
                "numbers": [f"SSN XXX-XX-{k[-4:]}" if v == "ssn" else f"Account ending {k[-2:]}"
                            for k, v in d.numbers.items()]}
            out["draft"]["found"] = [{"kind": f.kind, "spots": [self.spot(n, r) for r in f.rects]} for n, f in d.found]
            seen = {(f.kind, f.value or redactor.norm(f.text) or n) for n, f in d.found}
            out["draft"]["counts"] = {k: sum(kind == k for kind, _ in seen) for k in redactor.KINDS
                                      if any(kind == k for kind, _ in seen)}
            out["draft"]["sizes"] = [[r.width, r.height] for r in self.shapes]
            out["kinds"] = {k: v for k, v in redactor.KINDS.items() if k not in {"name", "custom"}}
        if self.result:
            nowhere = sum(not on for _, _, on in self.result.unlisted)
            out["result"] = {
                "items": [{"page": i.page, "kind": redactor.KINDS[i.kind], "label": i.label}
                          for i in self.result.items],
                # The page names people still showing itself, so only those without a page are counted here.
                "questions": [{"page": p, "text": redactor.unlisted_note(nowhere) if about_names else t}
                              for p, t in self.result.questions
                              for about_names in [t == redactor.unlisted_note(len(self.result.unlisted))]
                              if nowhere or not about_names],
                "unlisted": [{"role": role, "name": name, "pages": on,
                              "instead": next(iter(difflib.get_close_matches(name, self.result.unused, 1, 0.6)), "")}
                             for role, name, on in self.result.unlisted],
                "marks": [hashlib.sha256(i).hexdigest()[:16] for i in self.images],  # which pages changed
                "unused": self.result.unused, "sizes": self.sizes, "saveName": self.save_name}
        return out


def parse_request(body: dict, pages: int):
    """Turn the page's JSON into arguments, refusing anything malformed."""
    people = [redactor.Person(str(p["name"]).strip(), str(p["label"]).strip()[:40] or "[NAME]",
                           p.get("letters", True) is True, p.get("entity") is True)
              for p in body["people"] if redactor.norm(str(p["name"]))]
    if not people:
        raise redactor.RedactionError("add at least one person or business, so names can be hidden")
    keep = set(body.get("keep", []))
    if keep - redactor.KINDS.keys() or body.get("ssn") not in {"last4", "full"}:
        raise ValueError
    boxes = {}
    for n, areas in body.get("boxes", {}).items():
        if not 0 <= int(n) < pages:
            raise ValueError
        boxes[int(n)] = [[min(1.0, max(0.0, float(v))) for v in a] for a in areas if len(a) == 4]
    literals = [str(x) for x in body.get("literals", []) if redactor.norm(str(x))]
    return redactor.Profile(people, literals), keep, body["ssn"], boxes


def make_server(port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    token, session = secrets.token_urlsafe(24), Session()
    page = PAGE.read_text(encoding="utf-8")  # once, so an update while running cannot mix two versions

    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version = "TaxPdfRedactor", ""

        def log_message(self, *_):  # file names can be private: log nothing
            pass

        def reply(self, code: int, body: bytes = b"", kind: str = "application/json", extra=()):
            self.send_response(code)
            for k, v in (("Content-Type", kind), ("Content-Length", str(len(body))),
                         ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                         ("Referrer-Policy", "no-referrer"), ("X-Frame-Options", "DENY"), *extra):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def json(self, data, code=200):
            self.reply(code, json.dumps(data).encode())

        def allowed(self) -> bool:
            # Host check stops other web sites reaching us by renaming; the secret
            # header stops them sending requests at all.
            host = self.headers.get("Host", "")
            if host not in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}:
                self.reply(403)
                return False
            if self.command == "GET" and (self.path == "/" or self.path.startswith("/api/hello/")):
                return True
            if not hmac.compare_digest(self.headers.get("X-Redactor-Key", "").encode(), token.encode()):
                self.reply(403)
                return False
            return True

        def do_GET(self):
            if not self.allowed():
                return
            if self.headers.get("X-Doc", session.doc) != session.doc:
                return self.reply(409)
            if self.path == "/":
                nonce = secrets.token_urlsafe(16)
                csp = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                       "img-src blob:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
                       "frame-ancestors 'none'")
                html = page.replace("{{nonce}}", nonce)
                self.reply(200, html.encode(), "text/html; charset=utf-8",
                           [("Content-Security-Policy", csp)])
            elif self.path.startswith("/api/hello/"):  # prove who we are without the secret being sent
                asked = self.path.rsplit("/", 1)[1]
                self.json({"proof": hmac.new(token.encode(), asked.encode(), "sha256").hexdigest()})
            elif self.path == "/api/state":
                self.json(session.state())
            elif self.path == "/api/pdf" and session.result:
                self.reply(200, session.result.data, "application/pdf")
            elif self.path == "/api/report" and session.result:
                self.reply(200, redactor.report_text(session.save_name, session.result).encode(), "text/plain")
            elif self.path.startswith(("/api/page/", "/api/original/")):
                n = self.path.rsplit("/", 1)[1]
                images = session.images if self.path.startswith("/api/page/") else session.originals
                if n.isdigit() and int(n) < len(images):
                    self.reply(200, images[int(n)], "image/jpeg")
                else:
                    self.reply(404)
            else:
                self.reply(404)

        def do_POST(self):
            if not self.allowed():
                return
            try:
                size = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self.reply(411)
            if not 0 <= size <= MAX_PDF:
                return self.reply(413)
            body = self.rfile.read(size)
            doc = self.headers.get("X-Doc")
            if doc is not None and doc != session.doc:
                return self.json({"error": "another PDF was opened in a different window. Choose this PDF again"}, 409)
            if self.path == "/api/open":
                ok = session.start(session.open, body, unquote(self.headers.get("X-Name", "document.pdf")))
            elif self.path == "/api/pick":
                if not NATIVE:
                    return self.reply(404)
                ok = session.start(session.pick)
            elif self.path == "/api/unlock":
                if not session.raw:
                    return self.json({"error": "choose the PDF again"}, 409)
                ok = session.start(session.read, unquote(self.headers.get("X-Password", "")))
            elif self.path in {"/api/save/pdf", "/api/save/report"}:
                if session.busy or not session.result:
                    return self.json({"error": "there is nothing to save yet"}, 409)
                if not NATIVE and session.folder is None:
                    return self.reply(404)
                ok = session.start(session.save, self.path.rsplit("/", 1)[1])
            elif self.path == "/api/places":
                if session.busy or not session.pages:
                    return self.json({"error": "no document is ready"}, 409)
                try:
                    return self.json({"places": session.places(json.loads(body))})
                except (ValueError, KeyError, TypeError, AttributeError):
                    return self.json({"error": "the list could not be read"}, 400)
            elif self.path == "/api/redact":
                if session.busy or not session.pages:
                    return self.json({"error": "no document is ready"}, 409)
                try:
                    sent = json.loads(body)
                    args = parse_request(sent, len(session.pages))
                except redactor.RedactionError as e:
                    return self.json({"error": str(e)}, 400)
                except (ValueError, KeyError, TypeError, AttributeError):
                    return self.json({"error": "the list could not be read"}, 400)
                before, session.last = session.last, sent
                ok = session.start(session.redact, *args)
                if not ok:
                    session.last = before
            elif self.path == "/api/quit":
                self.json({})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            elif self.path == "/api/clear":
                session.stop(close=True)
                ok = True
            elif self.path == "/api/stop":
                if not session.stop(job=self.headers.get("X-Job")):
                    return self.json({"error": "that work has already ended"}, 409)
                ok = True
            else:
                return self.reply(404)
            self.json({"job": session.job} if ok else {"error": "still working on the last request"}, 200 if ok else 409)

    class Server(ThreadingHTTPServer):
        # On Windows, "reuse" would let another program share our port.
        allow_reuse_address = os.name != "nt"

    server = Server(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    # The secret sits after the #, which browsers never send over the network.
    return server, f"http://127.0.0.1:{server.server_port}/#{token}"


def main() -> int:
    ap = argparse.ArgumentParser(description="Open Tax PDF Redactor in your browser.")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-browser", action="store_true", help="print the address instead of opening it")
    ap.add_argument("--run-file", type=Path, help="record the process number and address here while running")
    a = ap.parse_args()
    if not redactor.TESSERACT:
        print(redactor.NEED_TESSERACT, file=sys.stderr)
        return 2
    server, url = make_server(a.port)
    print("Tax PDF Redactor is running on this computer only. Press Ctrl+C here to close it.", flush=True)
    if a.no_browser or not launch.show(url):
        print(url, flush=True)
    signal.signal(signal.SIGTERM, signal.default_int_handler)  # end cleanly, like Ctrl+C
    try:
        if a.run_file:
            redactor.write_private(a.run_file, f"{os.getpid()}\n{url}\n".encode())
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        launch.PAGE.unlink(missing_ok=True)
        if a.run_file:
            a.run_file.unlink(missing_ok=True)
    print("\nClosed. Nothing was kept.", flush=True)
    os._exit(0)  # do not wait for a page that is still being read


if __name__ == "__main__":
    sys.exit(main())
