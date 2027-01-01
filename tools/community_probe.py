"""Run only inside the disposable, offline CE test environment."""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock
import zipfile


def unload(manager):
    # CE catches on_unload errors and prints their traceback.
    errors = io.StringIO()
    with redirect_stderr(errors):
        manager.unload()
    if 'Traceback (most recent call last)' in errors.getvalue():
        raise ValueError(errors.getvalue()[-600:])


def check(host, archive, minimum, *, regression=False):
    sys.path.insert(0, str(host))
    from PySide6.QtWidgets import QApplication, QWidget
    from ddm import plugins, plugin_catalog_api as store, plugin_updates
    from ddm.version import VERSION

    if Path(plugins.__file__).resolve().parent.parent != host or VERSION != minimum:
        raise ValueError('本体来源或版本与声明不符')
    with zipfile.ZipFile(archive) as package:
        pid = package.namelist()[0].split('/')[0]
        manifest = json.loads(package.read(pid + '/plugin.json'))
    version = manifest['version']
    app = QApplication([])
    window = QWidget()  # Some plugins intentionally skip on_load without a window.
    controls = Mock()
    window.sidebar = SimpleNamespace(workspace_controls=controls)
    directory = Path.cwd() / 'plugins_user'
    manager = plugins.PluginManager(window=window, plugins_dir=str(directory), enabled=[pid])
    offer = dict(id=pid, version=version, available=True, **store._package_metadata(archive, pid, version))
    if offer['min_app_version'] != minimum or not store._compatible_offers([offer], VERSION)[0]['available']:
        raise ValueError('最低本体的商店不提供兼容安装')
    if plugin_updates.install(manager, archive, offer) != pid:
        raise ValueError('商店安装失败')
    print(f'CE {VERSION}: {pid} {version} installed', flush=True)
    try:
        manager.load()
        if manager.skipped or [p.version for p in manager.plugins] != [version]:
            raise ValueError(f'插件加载失败 {manager.skipped}')
        for capability, method in [('workspace', 'show_workspace'), ('local_interactions', 'register_local_interactions')]:
            if capability in manifest['host_capabilities'] and not callable(getattr(plugins.PluginContext, method, None)):
                raise ValueError(f'最低本体缺少声明的接口 PluginContext.{method}')
        print(f'workspace_registered={controls.add.called}', flush=True)
    finally:
        if regression:
            unload(manager)
        else:
            manager.unload()
    print('CE load OK', flush=True)
    if not regression:
        return

    # CE applies enable/disable changes with a fresh manager at startup.
    disabled = plugins.PluginManager(window=window, plugins_dir=str(directory), enabled=[])
    try:
        disabled.load()
        if disabled.plugins or [name for name, _ in disabled.skipped] != [pid]:
            raise ValueError('禁用后插件仍加载或已丢失')
    finally:
        unload(disabled)
    restarted = plugins.PluginManager(window=window, plugins_dir=str(directory), enabled=[pid])
    try:
        restarted.load()
        if restarted.skipped or [p.version for p in restarted.plugins] != [version]:
            raise ValueError(f'重新启用失败 {restarted.skipped}')
    finally:
        unload(restarted)
    if not restarted.remove_plugin(pid) or (directory / pid).exists():
        raise ValueError('插件卸载未完成')
    print('L2 lifecycle OK', flush=True)


if __name__ == '__main__':
    check(Path(sys.argv[1]).resolve(), sys.argv[2], sys.argv[3], regression=sys.argv[4:] == ['--l2'])
