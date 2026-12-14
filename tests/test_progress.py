"""Machine-readable progress lines (for the web UI's progress bars) and cancelling long commands."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import make_scanned_pdf, make_text_pdf, run
from doctools import progress
from test_scans import needs_tesseract

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def default_progress_setting(monkeypatch):
    monkeypatch.delenv("DOCTOOLS_PROGRESS", raising=False)


def progress_lines(stderr: str) -> list[dict]:
    return [json.loads(line[len(progress.PREFIX):]) for line in stderr.splitlines() if line.startswith(progress.PREFIX)]


def human_lines(stderr: str) -> list[str]:
    return [line for line in stderr.splitlines() if line and not line.startswith(progress.PREFIX)]


def check_steps(lines: list[dict], total: int, label: str = "") -> None:
    assert lines, "no progress lines"
    assert all(set(line) == {"done", "total", "label"} for line in lines)
    assert all(line["total"] == total for line in lines)
    done = [line["done"] for line in lines]
    assert done == sorted(done) and 0 <= done[0] and done[-1] <= total
    if label:
        assert all(line["label"].startswith(label) for line in lines)


# ---------- the helper ----------

def test_report_format(capsys):
    progress.report(3, 10, "Reading page 3 of 10")
    assert capsys.readouterr().err == '@@progress {"done": 3, "total": 10, "label": "Reading page 3 of 10"}\n'


def test_step_prints_human_and_machine_lines(capsys):
    callback = progress.step("Read page {done} of {total}", "Reading page {done} of {total}")
    callback(1, 2)
    err = capsys.readouterr().err
    assert human_lines(err) == ["Read page 1 of 2"]
    assert progress_lines(err) == [{"done": 1, "total": 2, "label": "Reading page 1 of 2"}]


def test_step_before_reports_finished_items(capsys):
    progress.step(None, "Shrinking page {done} of {total}", before=True)(1, 4)
    err = capsys.readouterr().err
    assert human_lines(err) == []
    assert progress_lines(err) == [{"done": 0, "total": 4, "label": "Shrinking page 1 of 4"}]


def test_no_machine_lines_on_a_terminal(monkeypatch, capsys):
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    progress.step()(1, 3)
    assert capsys.readouterr().err == "Step 1 of 3\n"


def test_setting_overrides_detection(monkeypatch, capsys):
    monkeypatch.setenv("DOCTOOLS_PROGRESS", "0")
    progress.report(1, 2)
    assert capsys.readouterr().err == ""
    monkeypatch.setenv("DOCTOOLS_PROGRESS", "1")
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    progress.report(1, 2)
    assert progress_lines(capsys.readouterr().err) == [{"done": 1, "total": 2, "label": ""}]


def test_track_reports_each_item(capsys):
    assert list(progress.track(iter("abc"), 3, "Saved {done} of {total}")) == ["a", "b", "c"]
    assert [line["done"] for line in progress_lines(capsys.readouterr().err)] == [0, 1, 2, 3]


# ---------- the slow commands ----------

@needs_tesseract
def test_ocr_progress(tmp_path, capsys):
    source = make_scanned_pdf(tmp_path / "scan.pdf", pages=3)
    assert run("pdf", "ocr", source, "-o", tmp_path / "out.pdf") == 0
    err = capsys.readouterr().err
    reading = [line for line in progress_lines(err) if line["label"].startswith("Reading")]
    check_steps(reading, 3, "Reading page")
    assert reading[-1] == {"done": 3, "total": 3, "label": "Reading page 3 of 3"}
    # The friendly lines are unchanged.
    assert human_lines(err) == ["Read page 1 of 3", "Read page 2 of 3", "Read page 3 of 3"]


def test_compress_progress(tmp_path, capsys):
    source = make_scanned_pdf(tmp_path / "scan.pdf", pages=4)
    assert run("pdf", "compress", source, "-o", tmp_path / "small.pdf") == 0
    err = capsys.readouterr().err
    check_steps(progress_lines(err), 4, "Shrinking page")
    assert human_lines(err) == [f"Step {n} of 4" for n in range(1, 5)]


def test_remove_blank_progress_without_human_lines_for_short_files(tmp_path, capsys):
    source = make_text_pdf(tmp_path / "text.pdf", pages=3)
    assert run("pdf", "remove-blank", source, "--json") == 0
    err = capsys.readouterr().err
    check_steps(progress_lines(err), 3, "Checking page")
    assert human_lines(err) == []


def test_images_progress(tmp_path, capsys):
    source = make_scanned_pdf(tmp_path / "scan.pdf", pages=3)
    assert run("pdf", "images", source, "--zip", "-o", tmp_path / "s.zip") == 0
    lines = progress_lines(capsys.readouterr().err)
    check_steps(lines, 3)
    assert lines[-1]["done"] == 3


def test_clean_progress(tmp_path, capsys):
    pytest.importorskip("cv2")
    from test_cleanup import save_scans, scan_image

    source = save_scans(tmp_path / "tilted.pdf", [scan_image(seed=n)[0] for n in range(3)])
    assert run("pdf", "clean", source, "-o", tmp_path / "clean.pdf") == 0
    err = capsys.readouterr().err
    lines = progress_lines(err)
    check_steps(lines, 3, "Cleaned page")
    assert lines[-1]["done"] == 3
    assert human_lines(err) == ["Step 1 of 3", "Step 2 of 3", "Step 3 of 3"]


def test_phone_scan_progress(tmp_path, capsys):
    pytest.importorskip("cv2")
    from test_phonescan import photos_pdf

    source = photos_pdf(tmp_path, indexes=[0, 1])
    # A fixed size needs no survey pass, so there is one step per page.
    assert run("pdf", "phone-scan", source, "--size", "a4", "-o", tmp_path / "fixed.pdf") == 0
    lines = progress_lines(capsys.readouterr().err)
    check_steps(lines, 2)
    assert lines[-1]["done"] == 2


def test_barcodes_progress(tmp_path, capsys):
    pytest.importorskip("zxingcpp")
    from test_barcodes import cover_page, image_pdf, text_page

    source = image_pdf(tmp_path / "coded.pdf", [text_page("One"), cover_page("A-1"), text_page("Two")])
    assert run("pdf", "barcodes", source, "--json") == 0
    captured = capsys.readouterr()
    assert [c["text"] for c in json.loads(captured.out)] == ["A-1"]  # stdout stays clean JSON
    lines = progress_lines(captured.err)
    check_steps(lines, 3, "Scanned page")
    assert human_lines(captured.err) == [f"Scanned page {n} of 3" for n in range(1, 4)]


# ---------- cancelling ----------

def _children(pid: int) -> list[int]:
    if sys.platform == "win32":
        command = f"(Get-CimInstance Win32_Process -Filter 'ParentProcessId={pid}').ProcessId"
        out = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True).stdout
    else:
        out = subprocess.run(["ps", "-o", "pid=", "--ppid", str(pid)], capture_output=True, text=True).stdout
    return [int(p) for p in out.split() if p.isdigit()]


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True, text=True).stdout
        return f'"{pid}"' in out
    return Path(f"/proc/{pid}").exists() and "Z" not in Path(f"/proc/{pid}/stat").read_text().split()[2:3]


def _start_ocr(tmp_path: Path, **popen) -> tuple[subprocess.Popen, Path, Path]:
    source = make_scanned_pdf(tmp_path / "big.pdf", pages=40, dpi=300)
    output = tmp_path / "out.pdf"
    temp = tmp_path / "temp"
    temp.mkdir()
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8", "DOCTOOLS_PROGRESS": "1",
           "TMP": str(temp), "TEMP": str(temp), "TMPDIR": str(temp)}
    process = subprocess.Popen(
        [sys.executable, "-m", "doctools", "pdf", "ocr", str(source), "-o", str(output)],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", **popen,
    )
    for line in process.stderr:
        if line.startswith(progress.PREFIX) and json.loads(line[len(progress.PREFIX):])["label"].startswith("Reading"):
            break
    else:
        process.wait()
        pytest.fail("OCR finished without reporting progress")
    return process, output, temp


def _wait_gone(pids: list[int], timeout: float = 10) -> list[int]:
    deadline = time.monotonic() + timeout
    left = pids
    while left and time.monotonic() < deadline:
        left = [pid for pid in left if _alive(pid)]
        if left:
            time.sleep(0.2)
    return left


@needs_tesseract
def test_killing_ocr_stops_tesseract(tmp_path):
    process, output, _ = _start_ocr(tmp_path)
    try:
        children = _children(process.pid)
        assert children, "expected Tesseract to be running"
    finally:
        process.kill()  # TerminateProcess on Windows: no clean-up code runs in Python
        process.communicate(timeout=30)
    # Orphans would keep the dead process as their parent; a Tesseract page takes seconds, so
    # anything still running a moment later was left behind.
    assert _wait_gone(children, timeout=1.5) == []
    assert _children(process.pid) == []
    assert not output.exists()


@needs_tesseract
def test_signal_cancels_ocr_cleanly(tmp_path):
    if sys.platform == "win32":
        process, output, temp = _start_ocr(tmp_path, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        stop = signal.CTRL_BREAK_EVENT
    else:
        process, output, temp = _start_ocr(tmp_path)
        stop = signal.SIGTERM
    try:
        children = _children(process.pid)
        assert children, "expected Tesseract to be running"
        process.send_signal(stop)
        _, err = process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
    assert process.returncode == 130, err
    assert "Cancelled" in err
    assert _wait_gone(children, timeout=1.5) == []
    assert _children(process.pid) == []
    assert not output.exists()
    assert list(temp.iterdir()) == []  # the OCR temp folder was removed


@pytest.mark.skipif(sys.platform != "win32", reason="the kill-on-close job object is Windows only")
def test_hard_kill_takes_child_programs_along(tmp_path):
    """Any program started through doctools.proc dies with doctools, even on TerminateProcess."""
    code = (
        "import sys, threading, time; from doctools import proc; proc.install();"
        "threading.Thread(target=proc.run, args=([sys.executable, '-c', 'import time; time.sleep(60)'],), daemon=True).start();"
        "time.sleep(60)"
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    env.pop("DOCTOOLS_NO_JOB", None)
    process = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, env=env)
    try:
        deadline = time.monotonic() + 20
        while not (children := _children(process.pid)) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert children
    finally:
        process.kill()
        process.wait(timeout=30)
    assert _wait_gone(children, timeout=5) == []
