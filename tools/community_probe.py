"""Run only inside the disposable, offline CE test environment."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock
import zipfile


def check(host, archive, minimum):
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
    manager = plugins.PluginManager(window=window, plugins_dir=str(Path.cwd() / 'plugins_user'), enabled=[pid])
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
        manager.unload()
    print('CE load OK', flush=True)


if __name__ == '__main__':
    check(Path(sys.argv[1]).resolve(), sys.argv[2], sys.argv[3])
