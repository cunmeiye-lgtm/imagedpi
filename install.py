"""Install the packaged skill into one or both Windows clients."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

NAME = "tattoo-print-prep"
SOURCE = Path(__file__).resolve().parent / "skills" / NAME
REQUIREMENTS = SOURCE / "scripts" / "requirements.txt"


def targets(client, home):
    codex = Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser()
    roots = {"codex": codex, "workbuddy": home / ".workbuddy"}
    names = ("codex", "workbuddy") if client == "both" else (client,)
    return [roots[name] / "skills" / NAME for name in names]


def runtime(home):
    base = Path(os.environ.get("LOCALAPPDATA") or home / ".local" / "share")
    key = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()[:12]
    env = base / "imagedpi" / f"{sys.implementation.cache_tag}-{key}"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        subprocess.run([sys.executable, "-I", "-m", "venv", str(env)], check=True)
    subprocess.run([str(python), "-I", "-m", "pip", "install", "--disable-pip-version-check",
                    "--only-binary=:all:", "-r", str(REQUIREMENTS)], check=True)
    subprocess.run([str(python), "-I", "-B", "-X", "utf8", str(SOURCE / "scripts" / "prepare.py"),
                    "--help"], check=True, stdout=subprocess.DEVNULL)
    return python


def install_one(folder, python):
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".imagedpi-", dir=folder.parent) as stage:
        bundle = Path(stage) / NAME
        shutil.copytree(SOURCE, bundle, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "python.txt", ".venv", ".git"))
        (bundle / "scripts" / "python.txt").write_text(str(python), encoding="utf8")
        if os.path.lexists(folder):
            raise FileExistsError(f"保留已有目录 {folder}")
        bundle.rename(folder)
    print(f"已安装 {folder}")


def deploy(client, home):
    paths = targets(client, home)
    if len({path.resolve() for path in paths}) != len(paths):
        raise ValueError("两个客户端指向同一目录，请仅选择一个")
    for path in paths:
        if os.path.lexists(path):
            raise FileExistsError(f"保留已有目录 {path}，请单独选择未安装的客户端")
    python = runtime(home)
    for folder in paths:
        install_one(folder, python)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--target", required=True, choices=("workbuddy", "codex", "both"))
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("请使用 Python 3.11 或以上版本，推荐 3.12")
    try:
        deploy(args.target, Path.home())
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"安装未完成：{exc}")
