"""Validate the freshly installed backend before any test can be skipped."""
from importlib import metadata
from pathlib import Path
import subprocess
import sys

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def resolve(filename):
    """Collect active requirements, including dependencies of selected extras."""
    found, visited = {}, set()

    def visit(requirement):
        name = canonicalize_name(requirement.name)
        dist = metadata.distribution(name)
        if dist.version not in requirement.specifier:
            raise RuntimeError(f"{requirement} 实际安装 {dist.version}")
        found[name] = dist.version
        for extra in requirement.extras or [""]:
            if (name, extra) in visited:
                continue
            visited.add((name, extra))
            for line in dist.requires or ():
                child = Requirement(line)
                if not child.marker or child.marker.evaluate({"extra": extra}):
                    visit(child)

    roots = []
    for line in Path(filename).read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            req = Requirement(line)
            if not req.marker or req.marker.evaluate():
                visit(req)
                roots.append(req)
    return roots, found


def verify_versions(output, candidate):
    direct, prod = resolve("requirements.in")
    resolve("requirements-test.txt")
    if not candidate:
        locked, _ = resolve("requirements.txt")
        pins = {canonicalize_name(r.name): str(r.specifier) for r in locked}
        if pins != {name: "==" + version for name, version in prod.items()}:
            raise RuntimeError("部署清单与已安装依赖不一致，请单独验证升级候选")
    ordered = []
    for req in direct:
        name = canonicalize_name(req.name)
        extra = "[" + ",".join(sorted(req.extras)) + "]" if req.extras else ""
        ordered.append(f"{name}{extra}=={prod.pop(name)}")
    transitive = [f"{key}=={version}" for key, version in sorted(prod.items())]
    lines = ["# Linux / CPython 3.11. Update from requirements.in only after an isolated run.",
             *ordered, "", "# Resolved transitive dependencies", *transitive]
    (output / "resolved.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"运行依赖 {len(direct)} 项直接依赖，{len(transitive)} 项传递依赖")


def preflight():
    # A broken sitecustomize must fail closed. This event performs no DNS lookup.
    try:
        sys.audit("socket.getaddrinfo", "offline.invalid", None, 0, 0, 0)
    except OSError:
        pass
    else:
        raise RuntimeError("测试网络隔离未生效")
    for name in ("ffmpeg", "ffprobe"):
        result = subprocess.check_output([name, "-version"], text=True, timeout=15)
        print(result.splitlines()[0])
    encoders = subprocess.check_output(["ffmpeg", "-hide_banner", "-encoders"], timeout=15)
    if b"libx264" not in encoders or b" aac " not in encoders:
        raise RuntimeError("FFmpeg 缺少 libx264 或 AAC 编码器")
    # Exercise the application loader, not just the Python distribution metadata.
    from bot.watermark_text import _engine
    _engine()
    print("RapidOCR 双模型加载成功")


if __name__ == "__main__":
    verify_versions(Path(sys.argv[1]), "--upgrade-check" in sys.argv)
    preflight()
