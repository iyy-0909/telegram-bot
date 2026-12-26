"""Fresh local acceptance for Linux x86_64. See docs/verification.md."""
import argparse
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
APPS = ("admin", "admin-mobile")
STEPS = ("python", "preflight", "schema", "backend", "admin", "admin-mobile")


def copy_source(work):
    # Never copy databases, login sessions, .env, existing dependencies or builds.
    for name in ("backend", "frontend-shared", *APPS):
        source = ROOT / name
        if source.is_symlink():
            raise ValueError(f"源码目录不能是符号链接 {source}")
        for path, dirs, files in os.walk(source):
            dirs[:] = [d for d in dirs if not d.startswith(".") and Path(path) / d not in work.parents and d not in {
                "dist", "node_modules", "data", "logs", "sessions", "downloads", "__pycache__"
            }]
            # backend/accounts is also an application package. Only copy its code.
            if Path(path) == source / "accounts":
                dirs.clear()
                files = [f for f in files if f in {"__init__.py", "manager.py", "session_storage.py"}]
            for filename in files:
                item = Path(path) / filename
                if item.is_symlink() or filename.startswith("."):
                    continue
                if name == "backend":
                    keep = item.suffix == ".py" or filename in {
                        "requirements.txt", "requirements.in", "requirements-test.txt"
                    }
                else:
                    keep = (item.suffix in {".vue", ".js", ".mjs", ".css", ".html", ".webmanifest", ".png"}
                            or filename in {"package.json", "package-lock.json"})
                if keep:
                    target = work / item.relative_to(ROOT)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(item, target)


def isolated_env(work):
    home = work / "home"
    home.mkdir()
    tmp = work / "tmp"
    tmp.mkdir()
    return {
        "PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(tmp), "TZ": "Asia/Shanghai",
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONNOUSERSITE": "1",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PIP_CONFIG_FILE": os.devnull,
        "PIP_DISABLE_PIP_VERSION_CHECK": "1", "HF_HUB_OFFLINE": "1",
        "DATABASE_URL": f"sqlite:///{work / 'test.db'}",
        "TELEGRAM_SESSION_STORAGE_ROOT": str(work / "test-sessions"),
        "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
        "NODE_OPTIONS": "--max-old-space-size=832 --max-semi-space-size=8 --v8-pool-size=1",
        "GOMAXPROCS": "1", "RAYON_NUM_THREADS": "1", "UV_THREADPOOL_SIZE": "1",
        "npm_config_userconfig": os.devnull, "npm_config_update_notifier": "false",
    }


def run(command, cwd, env, report, label, timeout=1200):
    log = report / (label + ".log")
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(command, env=env, cwd=cwd, stdout=stream,
                                stderr=subprocess.STDOUT, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{label} 失败，退出码 {result.returncode}，见 {log}")
    return log.read_text(encoding="utf-8", errors="replace")


def install(work, report, env, cache, args):
    backend = work / "backend"
    venv = work / "venv"
    run([sys.executable, "-I", "-m", "venv", str(venv)], work, env, report, "venv")
    env["PATH"] = str(venv / "bin") + os.pathsep + env["PATH"]
    pip = [str(venv / "bin/python"), "-I", "-m", "pip"]
    manifest = "requirements.in" if args.upgrade_check else "requirements.txt"
    requirements = ["-r", manifest, "-r", "requirements-test.txt"]
    # An upgrade trial must neither use nor populate the regular wheel cache.
    wheels = str(work / "candidates" if args.upgrade_check else cache / "wheels")
    if not args.offline:
        run([*pip, "wheel", "--prefer-binary", "--wheel-dir", wheels, *requirements],
            backend, env, report, "wheels")
    run([*pip, "install", "--no-index", "--no-compile", "--find-links", wheels, *requirements],
        backend, env, report, "install")
    run([*pip, "check"], backend, env, report, "pip-check")
    run([*pip, "freeze", "--all"], backend, env, report, "versions")
    # Select both executables from the same pinned test wheel, never the host PATH.
    binaries = venv / "lib/python3.11/site-packages/ffmpeg/binaries"
    for tool in ("ffmpeg", "ffprobe"):
        if not os.access(binaries / tool, os.X_OK):
            raise RuntimeError(f"缺少可执行的测试工具 {tool}")
    env["PATH"] = str(binaries) + os.pathsep + env["PATH"]
    guard = work / "guard"
    guard.mkdir()
    shutil.copyfile(ROOT / "tools/verify_offline.py", guard / "sitecustomize.py")
    env["PYTHONPATH"] = os.pathsep.join(map(str, (guard, backend, backend / "tests")))


def backend_tests(work, report, env, info):
    backend = work / "backend"
    paths = ["tests", *sorted(p.name for p in backend.glob("test_*.py"))]
    xml = report / "pytest.xml"
    try:
        run(["python", "-m", "pytest", "-q", "-rsf", "--tb=short", "-p", "no:cacheprovider",
             f"--junitxml={xml}", *paths], backend, env, report, "pytest")
    finally:
        if xml.is_file():
            cases = ElementTree.parse(xml).findall(".//testcase")
            misses = {}
            for tag in ("skipped", "failure", "error"):
                misses[tag] = [f"{c.get('classname')}.{c.get('name')}" for c in cases if c.find(tag) is not None]
            log = (report / "pytest.log").read_text(encoding="utf-8", errors="replace")
            summary = log.strip().splitlines()[-1] if log.strip() else ""
            warning_count = re.search(r"(\d+) warnings?\b", summary)
            subtests = re.search(r"(\d+) subtests? passed", summary)
            info.update(total=len(cases), skipped=misses["skipped"], failed=misses["failure"],
                        errors=misses["error"], summary=summary,
                        warnings=int(warning_count[1]) if warning_count else 0,
                        subtests_passed=int(subtests[1]) if subtests else 0)
    if not info.get("total") or info["skipped"] or info["failed"] or info["errors"]:
        raise RuntimeError(f"后端用例未完整执行，详见 {xml}")


def frontend_tests(app, work, report, env, cache, offline, info):
    cwd = work / app
    flags = ["--offline"] if offline else []
    run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund",
         "--cache", str(cache / "npm-cache"), *flags], cwd, env, report, app + "-install")
    run(["npm", "ls", "--depth=0"], cwd, env, report, app + "-versions")
    tests = sorted(str(p.relative_to(cwd)) for p in (cwd / "tests").glob("*.test.mjs"))
    if not tests:
        raise RuntimeError(f"{app} 缺少测试文件")
    label = app + "-tests"
    try:
        run(["node", "--test", "--test-reporter=tap", "--test-concurrency=1", *tests],
            cwd, env, report, label)
    finally:
        output = (report / (label + ".log")).read_text(encoding="utf-8", errors="replace")
        info.update({k: int(v) for k, v in re.findall(r"^# (pass|fail|skipped|todo|cancelled) (\d+)", output, re.M)})
    if not info.get("pass") or any(info.get(key, -1) for key in ("fail", "skipped", "todo", "cancelled")):
        raise RuntimeError(f"{app} 用例未完整执行")
    run(["npm", "run", "build"], cwd, env, report, app + "-build")
    if not (cwd / "dist/index.html").is_file():
        raise RuntimeError(f"{app} 缺少构建结果")


def verify(args, report, work):
    cache = (args.cache or (work / "packages")).resolve()
    env = isolated_env(work)
    results = {key: {"status": "not_run"} for key in STEPS}
    summary = {"python": platform.python_version(), "upgrade_check": args.upgrade_check,
               "offline": args.offline, "steps": results, "warnings": {}}

    def step(name, function):
        info = results[name]
        start = time.monotonic()
        print(f"[{name}] starting", flush=True)
        try:
            function(info)
            info["status"] = "passed"
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, ElementTree.ParseError) as exc:
            info.update(status="failed", error=str(exc))
        for log in report.glob("*.log"):
            lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
            warnings = [line.strip().replace(str(work) + os.sep, "") for line in lines
                        if re.search(r"\(!\)|warn(?:ing)?\b|\bdeprecated\b|cannot interpret", line, re.I)]
            if warnings:
                summary["warnings"][log.name] = warnings
        info["seconds"] = round(time.monotonic() - start, 2)
        (report / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[{name}]", info, flush=True)
        return info["status"] == "passed"

    def python_setup(info):
        copy_source(work)
        install(work, report, env, cache, args)

    def preflight(info):
        cmd = ["python", str(ROOT / "tools/verify_runtime.py"), str(report)]
        if args.upgrade_check:
            cmd.append("--upgrade-check")
        info["checks"] = run(cmd, work / "backend", env, report, "preflight", 150).splitlines()[-6:]

    def schema(info):
        for index in (1, 2):
            run(["python", "-m", "init_db"], work / "backend", env, report, f"schema-{index}", 120)
        if not (work / "test.db").is_file():
            raise RuntimeError("临时数据库未正确初始化")

    def frontend(info):
        info["node"] = run(["node", "--version"], work, env, report, app + "-node", 20).strip()
        info["npm"] = run(["npm", "--version"], work, env, report, app + "-npm", 20).strip()
        frontend_tests(app, work, report, env, cache, args.offline, info)
        if args.keep_builds:
            shutil.copytree(work / app / "dist", report / app / "dist")

    if step("python", python_setup) and step("preflight", preflight) and step("schema", schema):
        step("backend", lambda info: backend_tests(work, report, env, info))
    for app in APPS:
        step(app, frontend)
    return all(info["status"] == "passed" for info in results.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, help="Dedicated download cache (wheels/ and npm-cache/)")
    parser.add_argument("--offline", action="store_true", help="Require an existing --cache without downloading")
    parser.add_argument("--upgrade-check", action="store_true", help="Test candidates from requirements.in separately")
    parser.add_argument("--keep-builds", action="store_true", help="Keep both dist directories for browser checks")
    parser.add_argument("--output", type=Path, help="Parent directory for a new private report folder")
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 11) or sys.platform != "linux" or platform.machine() != "x86_64":
        parser.error("请使用 Linux x86_64 和 Python 3.11，与已验证的运行环境保持一致")
    if args.offline and (not args.cache or args.upgrade_check):
        parser.error("--offline 需要已填充的 --cache，不能与 --upgrade-check 同用")
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    report = Path(tempfile.mkdtemp(prefix="clone-verify-", dir=args.output)).resolve()
    print(f"验收记录 {report}", flush=True)
    with tempfile.TemporaryDirectory(dir=report, prefix="run-") as temp:
        return 0 if verify(args, report, Path(temp)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
