"""Check the DDCut ZIP with the selected host's real plugin loader."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from zipfile import ZipFile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--expect-rejected', action='store_true')
    args = parser.parse_args()
    package = args.package.resolve()
    host = args.host.resolve()
    plugin_id = 'ddcut_replay'
    with ZipFile(package) as archive:
        assert archive.testzip() is None
        assert len(archive.namelist()) == len(set(archive.namelist()))
        assert all(name.startswith(plugin_id + '/') for name in archive.namelist())
        manifest = json.loads(archive.read(f'{plugin_id}/plugin.json'))
    assert manifest['id'] == plugin_id
    source = Path(__file__).resolve().parents[1] / 'plugins/DDCut_Replay/plugin.json'
    assert manifest == json.loads(source.read_text(encoding='utf-8')), manifest
    assert manifest['min_app_version'] == '0.9', manifest

    sys.path.insert(0, str(host))
    os.chdir(host)
    os.environ['DDM_NO_SAVE'] = '1'
    from ddm.plugins import PluginManager

    with tempfile.TemporaryDirectory(prefix='ddcut-compatibility-') as directory:
        manager = PluginManager(plugins_dir=directory, enabled=[])
        assert manager.install_zip(str(package)) == plugin_id
        assert not manager.plugins
        manager.load()
        try:
            if args.expect_rejected:
                assert not manager.plugins
                assert len(manager.skipped) == 1, manager.skipped
                skipped_id, reason = manager.skipped[0]
                assert skipped_id == plugin_id and '此插件需要本体 0.9 或更高版本' in reason, reason
            else:
                assert not manager.skipped, manager.skipped
                assert [(plugin.context.name, plugin.version) for plugin in manager.plugins] == [
                    (plugin_id, manifest['version'])]
        finally:
            manager.unload()
    print('PASS: DDCut host-version check')


if __name__ == '__main__':
    main()
