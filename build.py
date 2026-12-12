"""一键打包：生成 exe → 组装 release 文件夹 → 打 zip。

用法（在项目根目录）：
    .venv\\Scripts\\python build.py

需要先装好依赖：
    python -m venv .venv
    .venv\\Scripts\\pip install -r requirements.txt pyinstaller
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "海斗年度报告"
VERSION = "v1.0"
DIST = HERE / "dist"
RELEASE = HERE / "release"
SHIP = RELEASE / NAME
ZIP = RELEASE / f"{NAME}_{VERSION}.zip"


def run(*args: str) -> None:
    print("$", " ".join(args))
    r = subprocess.run(args, cwd=HERE)
    if r.returncode:
        sys.exit(f"失败：{args[0]} 返回 {r.returncode}")


def build_exe() -> None:
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
        "--name", NAME,
        "--icon", str(HERE / "app.ico"),
        "--version-file", str(HERE / "version_info.txt"),
        "--add-data", "data;data",
        "--add-data", f"{HERE / 'app.ico'};.",
        "--exclude-module", "numpy",
        "--exclude-module", "cv2",
        "--exclude-module", "PySide6",
        "--exclude-module", "requests",
        "app.py")


def assemble() -> None:
    if RELEASE.exists():
        shutil.rmtree(RELEASE)
    (SHIP / "picture").mkdir(parents=True)
    shutil.copy2(DIST / f"{NAME}.exe", SHIP / f"{NAME}.exe")
    for txt in ("使用说明.txt", "致谢与许可.txt"):
        src = HERE / txt
        if src.is_file():
            shutil.copy2(src, SHIP / txt)

    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(SHIP.rglob("*")):
            arc = Path(NAME) / path.relative_to(SHIP)
            zf.write(path, str(arc)) if path.is_file() else None
        zf.writestr(f"{NAME}/picture/", "")      # 空目录也带上


def main() -> int:
    try:
        import PyInstaller  # noqa: F401
        import PIL           # noqa: F401
    except ImportError:
        print("缺依赖，先装：\n"
              "  python -m venv .venv\n"
              "  .venv\\Scripts\\pip install -r requirements.txt pyinstaller")
        return 1

    build_exe()
    assemble()
    size = ZIP.stat().st_size / 1048576
    print(f"\n完成：{ZIP}  ({size:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
