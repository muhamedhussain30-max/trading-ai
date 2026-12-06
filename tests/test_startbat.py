"""
Task 8 — Verify start.bat logic step by step before the real end-to-end launch.
Tests every condition the bat checks without actually launching the GUI windows.
"""
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import json
import shutil
from pathlib import Path

ROOT      = Path(__file__).resolve().parents[1]
BACKEND   = ROOT / "backend"
FRONTEND  = ROOT / "frontend"
VENV_PY   = ROOT / ".venv" / "Scripts" / "python.exe" if (ROOT / ".venv" / "Scripts" / "python.exe").exists() else ROOT / "venv" / "Scripts" / "python.exe"
NPM       = Path(shutil.which("npm.cmd") or shutil.which("npm") or r"C:\Program Files\nodejs\npm.cmd")
START_BAT = ROOT / "start.bat"

PASS = FAIL = 0

def check(label, cond, detail=""):
    global PASS, FAIL
    sym = "[PASS]" if cond else "[FAIL]"
    PASS += cond; FAIL += (not cond)
    suf = f"  [{detail}]" if detail else ""
    print(f"  {sym} {label}{suf}")
    return cond

def run(cmd, cwd=None, timeout=30):
    """Run a command, return (stdout, returncode)."""
    try:
        r = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout
        )
        return r.stdout.strip() + r.stderr.strip(), r.returncode
    except subprocess.TimeoutExpired:
        return "TIMEOUT", 1
    except Exception as e:
        return str(e), 1

def main():
    print("=" * 60)
    print("  Task 8 — start.bat Step-by-Step Verification")
    print("=" * 60)

    # ── [1] File exists and is non-empty ─────────────────────────────────────────
    print("\n[1] start.bat file checks")
    check("start.bat exists",          START_BAT.exists())
    content = START_BAT.read_text(encoding="ascii", errors="replace")
    check("Non-empty (>50 lines)",     len(content.splitlines()) > 50,
          f"{len(content.splitlines())} lines")
    check("Has @echo off",             "@echo off" in content)
    check("Has npm install step",          "npm install" in content or "npm.cmd\" install" in content)
    check("No colour escape codes",    "\x1b[" not in content and "[9" not in content[:100])

    # ── [2] Hardcoded paths exist ─────────────────────────────────────────────────
    print("\n[2] Path checks (hardcoded in start.bat)")
    check("ROOT path exists",          ROOT.exists(),       str(ROOT))
    check("BACKEND path exists",       BACKEND.exists(),    str(BACKEND))
    check("FRONTEND path exists",      FRONTEND.exists(),   str(FRONTEND))
    check("VENV python.exe exists",    VENV_PY.exists(),    str(VENV_PY))
    check("npm.cmd exists",            NPM.exists(),        str(NPM))
    check("backend .env exists",      (BACKEND / ".env").exists())
    check("backend requirements.txt", (BACKEND / "requirements.txt").exists())
    check("frontend package.json",    (FRONTEND / "package.json").exists())

    # ── [3] Step 1 — Python venv ─────────────────────────────────────────────────
    print("\n[3] Step 1 — Python venv")
    out, rc = run([str(VENV_PY), "--version"])
    check("venv python runs",          rc == 0, out)
    check("Python is 3.11 or 3.12",   "3.11" in out or "3.12" in out, out)

    # ── [4] Step 2 — Backend packages ────────────────────────────────────────────
    print("\n[4] Step 2 — Backend packages")
    pkgs = "fastapi, uvicorn, sqlalchemy, pandas, xgboost, groq, httpx, aiosqlite, websockets"
    out, rc = run([str(VENV_PY), "-c", f"import {pkgs}; print('ALL_OK')"])
    check("All required packages importable", rc == 0 and "ALL_OK" in out, out[:80])

    for pkg in ["fastapi", "uvicorn", "pandas", "xgboost", "groq", "httpx", "sqlalchemy"]:
        out2, rc2 = run([str(VENV_PY), "-c", f"import {pkg}; print({pkg}.__version__ if hasattr({pkg},'__version__') else 'ok')"])
        check(f"  {pkg} importable", rc2 == 0, out2[:40])

    # ── [5] Step 3 — Frontend node_modules ───────────────────────────────────────
    print("\n[5] Step 3 — Frontend packages")
    node_modules = FRONTEND / "node_modules"
    if node_modules.exists():
        check("node_modules exists (skip npm install)", True,
              f"{sum(1 for _ in node_modules.iterdir())} packages")
    else:
        print("  node_modules missing — testing npm install via pushd...")
        out, rc = run(
            ["cmd", "/c", f'pushd "{FRONTEND}" && "{NPM}" install'],
            timeout=180
        )
        check("npm install with pushd succeeded", rc == 0, out[-100:])

    out, rc = run(["cmd", "/c", str(NPM), "--version"])
    check("npm --version works", rc == 0, out.strip())

    out, rc = run(["cmd", "/c", f'"{NPM}" run --if-present echo_test'],
                  cwd=str(FRONTEND))
    # just check npm itself is reachable from FRONTEND via this path
    check("npm reachable from frontend dir", rc == 0, out.strip())

    # ── [6] Step 4 — Backend launch (non-interactive) ────────────────────────────
    print("\n[6] Step 4 — Backend launch test")
    # Start backend directly (not via start.bat window) to test it boots cleanly
    proc = subprocess.Popen(
        [str(VENV_PY), "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", "8099"],
        cwd=str(BACKEND),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )

    # Probe readiness directly; reading a pipe line can block beyond the deadline.
    deadline = time.monotonic() + 12
    health = None
    health_error = "backend did not become ready within 12 seconds"
    while time.monotonic() < deadline and proc.poll() is None:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8099/api/health", timeout=1) as response:
                health = json.loads(response.read())
            break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            health_error = str(exc)
            time.sleep(0.2)

    try:
        check("Backend process started", proc.poll() is None, "process alive")
        check("Backend startup complete", health is not None, health_error)
        if health is not None:
            check("Backend health endpoint OK", health.get("status") == "ok",
                  f"status={health.get('status')}")
            check("Upstox configured in live launch", health.get("upstox_configured") is True)
            check("Groq configured in live launch", health.get("groq_configured") is True)
            check("Market status present", health.get("market_status") in ("OPEN", "CLOSED", "PRE_MARKET"),
                  health.get("market_status"))
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=5)
    check("Backend process terminates cleanly", proc.returncode is not None)

    # ── [7] Step 5 — Frontend build check ────────────────────────────────────────
    print("\n[7] Step 5 — Frontend build check")
    # Verify vite config and package.json have dev script
    pkg_json = json.loads((FRONTEND / "package.json").read_text())
    check("package.json has 'dev' script",    "dev" in pkg_json.get("scripts",{}),
          str(pkg_json.get("scripts",{}).get("dev","")))
    check("package.json has 'build' script",  "build" in pkg_json.get("scripts",{}))
    check("vite.config.ts exists",            (FRONTEND / "vite.config.ts").exists())
    check("tailwind.config.js exists",        (FRONTEND / "tailwind.config.js").exists())
    check("tsconfig.json exists",             (FRONTEND / "tsconfig.json").exists())
    check("src/App.tsx exists",               (FRONTEND / "src" / "App.tsx").exists())
    check("src/main.tsx exists",              (FRONTEND / "src" / "main.tsx").exists())
    check("index.html exists",                (FRONTEND / "index.html").exists())

    # ── [8] start.bat syntax — run to the package check then exit ────────────────
    print("\n[8] start.bat dry-run (steps 1–3 only)")
    # Create a modified test version that exits after step 3
    dry_content = content.replace(
        ":start_backend",
        ":start_backend\necho DRY_RUN_OK\ngoto :eof\n",
    )
    dry_bat = ROOT / "tests" / "_dry_start.bat"
    try:
        dry_bat.write_text(dry_content, encoding="ascii")
        out, rc = run(["cmd", "/c", str(dry_bat)], cwd=str(ROOT), timeout=60)
    finally:
        dry_bat.unlink(missing_ok=True)

    check("start.bat steps 1-3 complete without error", rc == 0 and "DRY_RUN_OK" in out,
          out.replace("\n"," ")[-150:])
    check("start.bat shows disclaimer banner",  "ANALYSIS ONLY" in out)
    check("start.bat shows venv OK",            "venv OK" in out)
    check("start.bat shows backend packages OK","Backend packages OK" in out)
    check("start.bat shows frontend OK",        "node_modules OK" in out or
                                                 "packages installed" in out.lower())

    # ── Summary ───────────────────────────────────────────────────────────────────
    print("\n" + "=" * 60)
    print(f"  RESULTS: {PASS} passed   {FAIL} failed   ({PASS+FAIL} total)")
    if FAIL == 0:
        print("  [PASS] ALL TASK-8 TESTS PASSED")
        print("\n  start.bat is verified and ready to double-click.")
        print("  It will:")
        print("    1. Check / create the Python venv")
        print("    2. Install backend packages if missing")
        print("    3. Run npm install if node_modules is absent")
        print("    4. Open 'AI Analyzer - Backend' terminal on port 8000")
        print("    5. Open 'AI Analyzer - Frontend' terminal on port 5173")
        print("    6. Auto-open http://localhost:5173 in the browser")
    else:
        print(f"  ⚠️   {FAIL} test(s) failed")
    print("=" * 60)
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == '__main__':
    main()
