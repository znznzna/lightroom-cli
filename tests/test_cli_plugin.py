import os

import pytest
from click.testing import CliRunner

from cli.main import cli
from lightroom_sdk.paths import PLUGIN_NAME


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def needs_symlinks(tmp_path):
    """Windows allows symlinks only with admin rights or developer mode; --dev copies then"""
    link = tmp_path / "symlink-check"
    try:
        link.symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        if os.environ.get("CI"):
            raise  # must fail loudly on CI
        pytest.skip("this account may not create symlinks")
    link.unlink()


class TestPluginInstall:
    def test_install_copy(self, tmp_path, monkeypatch, runner):
        modules_dir = tmp_path / "Modules"
        monkeypatch.setenv("LR_PLUGIN_DIR", str(modules_dir))
        result = runner.invoke(cli, ["plugin", "install"])
        assert result.exit_code == 0
        assert "installed" in result.output.lower() or "Plugin installed" in result.output
        dest = modules_dir / PLUGIN_NAME
        assert dest.exists()
        assert not dest.is_symlink()
        assert (dest / "Info.lua").exists()

    def test_install_dev_symlink(self, tmp_path, monkeypatch, runner, needs_symlinks):
        modules_dir = tmp_path / "Modules"
        monkeypatch.setenv("LR_PLUGIN_DIR", str(modules_dir))
        result = runner.invoke(cli, ["plugin", "install", "--dev"])
        assert result.exit_code == 0
        assert "symlink" in result.output.lower()
        dest = modules_dir / PLUGIN_NAME
        assert dest.is_symlink()

    def test_install_overwrites_existing(self, tmp_path, monkeypatch, runner):
        modules_dir = tmp_path / "Modules"
        monkeypatch.setenv("LR_PLUGIN_DIR", str(modules_dir))
        runner.invoke(cli, ["plugin", "install"])
        result = runner.invoke(cli, ["plugin", "install"])
        assert result.exit_code == 0

    def test_install_quiet(self, tmp_path, monkeypatch, runner):
        modules_dir = tmp_path / "Modules"
        monkeypatch.setenv("LR_PLUGIN_DIR", str(modules_dir))
        result = runner.invoke(cli, ["plugin", "install", "--quiet"])
        assert result.exit_code == 0
        assert result.output.strip() == ""


class TestPluginUninstall:
    def test_uninstall_copy(self, tmp_path, monkeypatch, runner):
        modules_dir = tmp_path / "Modules"
        monkeypatch.setenv("LR_PLUGIN_DIR", str(modules_dir))
        runner.invoke(cli, ["plugin", "install"])
        result = runner.invoke(cli, ["plugin", "uninstall"])
        assert result.exit_code == 0
        assert "uninstalled" in result.output.lower()
        dest = modules_dir / PLUGIN_NAME
        assert not dest.exists()

    def test_uninstall_symlink(self, tmp_path, monkeypatch, runner, needs_symlinks):
        modules_dir = tmp_path / "Modules"
        monkeypatch.setenv("LR_PLUGIN_DIR", str(modules_dir))
        runner.invoke(cli, ["plugin", "install", "--dev"])
        assert (modules_dir / PLUGIN_NAME).is_symlink()
        result = runner.invoke(cli, ["plugin", "uninstall"])
        assert result.exit_code == 0
        dest = modules_dir / PLUGIN_NAME
        assert not dest.exists()

    def test_uninstall_not_installed(self, tmp_path, monkeypatch, runner):
        modules_dir = tmp_path / "Modules"
        modules_dir.mkdir(parents=True)
        monkeypatch.setenv("LR_PLUGIN_DIR", str(modules_dir))
        result = runner.invoke(cli, ["plugin", "uninstall"])
        assert result.exit_code == 0
        assert "not installed" in result.output.lower()


class TestPluginStatus:
    def test_status_not_installed(self, tmp_path, monkeypatch, runner):
        modules_dir = tmp_path / "Modules"
        modules_dir.mkdir(parents=True)
        monkeypatch.setenv("LR_PLUGIN_DIR", str(modules_dir))
        result = runner.invoke(cli, ["plugin", "status"])
        assert result.exit_code == 0
        assert "not installed" in result.output.lower()

    def test_status_installed_copy(self, tmp_path, monkeypatch, runner):
        modules_dir = tmp_path / "Modules"
        monkeypatch.setenv("LR_PLUGIN_DIR", str(modules_dir))
        runner.invoke(cli, ["plugin", "install"])
        result = runner.invoke(cli, ["plugin", "status"])
        assert result.exit_code == 0
        assert "copy" in result.output.lower()

    def test_status_installed_symlink(self, tmp_path, monkeypatch, runner, needs_symlinks):
        modules_dir = tmp_path / "Modules"
        monkeypatch.setenv("LR_PLUGIN_DIR", str(modules_dir))
        runner.invoke(cli, ["plugin", "install", "--dev"])
        assert (modules_dir / PLUGIN_NAME).is_symlink()
        result = runner.invoke(cli, ["plugin", "status"])
        assert result.exit_code == 0
        assert "installed (symlink" in result.output.lower()


from unittest.mock import patch


def test_plugin_install_dev_windows_fallback(tmp_path):
    """Windows で --dev 指定時に symlink 失敗したら copytree にフォールバック"""
    from click.testing import CliRunner

    from cli.commands.plugin import install

    source = tmp_path / "source_plugin"
    source.mkdir()
    (source / "Info.lua").write_text("return {}")

    dest_dir = tmp_path / "Modules"
    dest_dir.mkdir()

    with (
        patch("cli.commands.plugin.get_plugin_source_dir", return_value=source),
        patch("cli.commands.plugin.get_lightroom_modules_dir", return_value=dest_dir),
        patch("os.name", "nt"),
        patch("pathlib.Path.symlink_to", side_effect=OSError("symlink not supported")),
    ):
        runner = CliRunner()
        result = runner.invoke(install, ["--dev"])
        assert result.exit_code == 0
        out = result.output.lower()
        assert "copytree" in out or "copy" in out or "installed" in out
        dest = dest_dir / "lightroom-cli-bridge.lrplugin"
        assert dest.exists()
