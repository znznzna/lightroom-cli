"""
OS 横断のパス解決モジュール。
優先順位: 環境変数 > OS判定デフォルト

全OS: tempfile.gettempdir() を使用（Lightroom SDK の LrPathUtils.getStandardFilePath("temp") と一致）
macOS では /tmp ではなく /var/folders/... が実際のテンポラリディレクトリとなるため /tmp ハードコードは不可

On macOS without TMPDIR (e.g. an MCP server launched by a GUI app such as Claude Desktop),
tempfile.gettempdir() returns /tmp. In that case `getconf DARWIN_USER_TEMP_DIR` gives the
per-user temp dir that Lightroom uses.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_NAME = "lightroom-cli-bridge.lrplugin"


def _darwin_user_temp_dir() -> Path | None:
    """Return the macOS per-user temp dir (/var/folders/.../T/), or None if it cannot be resolved."""
    try:
        out = subprocess.run(
            ["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(out) if out else None


def _temp_dir() -> Path:
    if sys.platform == "darwin" and not os.environ.get("TMPDIR"):
        darwin_tmp = _darwin_user_temp_dir()
        if darwin_tmp is not None:
            return darwin_tmp
    return Path(tempfile.gettempdir())


def get_port_file() -> Path:
    env = os.environ.get("LR_PORT_FILE")
    if env:
        return Path(env)
    return _temp_dir() / "lightroom_ports.txt"


def get_lightroom_modules_dir() -> Path:
    env = os.environ.get("LR_PLUGIN_DIR")
    if env:
        return Path(env)

    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Adobe" / "Lightroom" / "Modules"
    elif sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "")
        return Path(appdata) / "Adobe" / "Lightroom" / "Modules"
    else:
        raise RuntimeError(
            "Unsupported platform for Lightroom Classic. Set LR_PLUGIN_DIR environment variable to override."
        )


def get_plugin_source_dir() -> Path:
    return Path(__file__).parent / "plugin"
