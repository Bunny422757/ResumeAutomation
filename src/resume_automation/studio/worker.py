"""Supervise each batch in a time-bounded process. SQLite leases fence stale workers."""

import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import time

import requests

from .config import Settings
from .conversion import convert
from .store import Store
from .uploads import BatchError, output_name

log = logging.getLogger(__name__)


def process_batch(store, batch, lease, folder):
    for slot in store.pending(batch):
        target = folder / str(slot)
        try:
            source = store.source(batch, slot)
            target.mkdir(parents=True)
            result = convert(source["suffix"], source["source"], target, store.settings.template)
            store.save(
                batch,
                lease,
                slot,
                output_name(slot, source["name"]),
                result.document.read_bytes(),
                result.preview.read_bytes(),
                result.warnings,
            )
        except Exception as exc:
            log.error("Conversion failed batch=%s slot=%s error_type=%s", batch, slot, type(exc).__name__)
            if isinstance(exc, BatchError):
                message = str(exc)
            elif isinstance(exc, requests.RequestException):
                message = "The extraction service is unavailable. Try again later."
            else:
                message = "Conversion could not finish. Check the original file or contact the operator."
            store.fail(batch, lease, f"Resume {slot}: {message}")
            return
        finally:
            shutil.rmtree(target, ignore_errors=True)


def clean_scratch(store):
    root = store.settings.directory / "work"
    for folder in root.glob("*/*"):
        if not (
            re.fullmatch("[0-9a-f]{32}", folder.parent.name) and re.fullmatch("[0-9a-f]{32}", folder.name)
        ):
            continue
        with store.connection() as db:
            active = db.execute(
                "SELECT 1 FROM batches WHERE id=? AND lease=?", (folder.parent.name, folder.name)
            ).fetchone()
        if not active:
            shutil.rmtree(folder, ignore_errors=True)
            try:
                folder.parent.rmdir()
            except OSError:
                pass


def run_once(store):
    claim = store.claim()
    if claim is None:
        return False
    batch, lease = claim
    root = store.settings.directory / "work" / batch
    folder = root / lease
    folder.mkdir(parents=True, mode=0o700)
    log.info("Processing batch=%s", batch)
    try:
        child = subprocess.Popen(
            [sys.executable, "-m", "resume_automation.studio.worker", batch, lease],
            start_new_session=os.name != "nt",
            env={**os.environ, "STUDIO_DATA_DIR": str(store.settings.directory)},
        )
        if child.wait(timeout=store.settings.timeout):
            store.interrupted(batch, lease)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"], capture_output=True, check=False)
        else:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        child.wait()
        store.fail(batch, lease, "Processing exceeded the time limit. Try a smaller or clearer document.")
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        try:
            root.rmdir()
        except OSError:
            pass
    return True


def serve_worker(settings, stop):
    store = Store(settings)
    store.initialize()
    next_cleanup = 0
    while not stop.is_set():
        try:
            if time.monotonic() >= next_cleanup:
                clean_scratch(store)
                next_cleanup = time.monotonic() + 60
            if not run_once(store):
                stop.wait(1)
        except Exception as exc:
            log.error("Worker unavailable error_type=%s", type(exc).__name__)
            stop.wait(3)


if __name__ == "__main__":
    settings = Settings.load()
    batch, lease = sys.argv[1:]
    process_batch(Store(settings), batch, lease, settings.directory / "work" / batch / lease)
