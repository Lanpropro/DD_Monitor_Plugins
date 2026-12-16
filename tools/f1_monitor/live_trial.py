"""Open an isolated F1 viewer with saved rooms or two stock CCTV sports feeds."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import traceback
from unittest.mock import patch
from urllib.parse import urlsplit
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
CCTV_FEEDS = (*range(1, 16), *range(19, 29))  # IPTV Play 1.1, cctv_sports.CLEAR_FEEDS


def selected_rooms(filename, followed_peer=None, cctv_feeds=None):
    if cctv_feeds is not None:
        if followed_peer is not None or len(cctv_feeds) != 2 or len(set(cctv_feeds)) != 2:
            raise ValueError('Select two different CCTV feeds as main and secondary')
        if any(number not in CCTV_FEEDS for number in cctv_feeds):
            raise ValueError('IPTV Play 1.1 provides CCTV clear feeds 1-15 and 19-28')
        main, peer = (f'm3u:preset:cctv-sports-live-{number}' for number in cctv_feeds)
        return main, peer, {}
    # Project just the two room IDs and their main selection. Other settings
    # (in particular accounts, cookies, and headers) never enter trial state.
    import sqlite3

    with sqlite3.connect(':memory:') as db:
        data = filename.read_text(encoding='utf-8-sig')
        main, = db.execute("SELECT json_extract(?, '$.plugins.f1_play.main_room')", (data,)).fetchone()
        ids = [item[0] for item in db.execute(
            "SELECT json_extract(value,'$.room_id') FROM json_each(?, '$.plugins.f1_play.rooms')", (data,))]
        if followed_peer is not None:
            followed = [str(value) for value, in db.execute(
                "SELECT value FROM json_each(?, '$.rooms') WHERE type IN ('text','integer')", (data,))]
            native = [room for room in followed if room.startswith('m3u:')]
            if len(native) != 1 or followed_peer not in followed:
                raise ValueError('Expected one followed IPTV and a followed commentary room')
            main = native[0]
            ids = [main, followed_peer]
        if len(ids) != 2 or len(set(ids)) != 2 or main not in ids or not main.startswith('m3u:'):
            raise ValueError('Expected an IPTV main and one commentary room')
        peer = next(key for key in ids if key != main)
        if not re.fullmatch(r'(douyu:)?[1-9][0-9]*', peer):
            raise ValueError('Unsupported commentary platform')
        settings = {}
        if not main.startswith('m3u:preset:'):
            row = db.execute("SELECT json_extract(value,'$.url') FROM json_each(?, '$.plugins.m3u_live.channels') "
                             "WHERE key=?", (data, main)).fetchone()
            address = urlsplit(row[0]) if row and row[0] else None
            if not address or address.scheme not in ('https', 'http') or not address.hostname or address.username:
                raise ValueError('Expected a public IPTV channel')
            settings = {'m3u_live': {'channels': {main: {'name': 'IPTV', 'url': row[0]}}}}
    return main, peer, settings


def state(output, phase, **fields):
    tmp = output / 'state.tmp'
    tmp.write_text(json.dumps(dict(pid=os.getpid(), phase=phase, **fields)), encoding='utf-8')
    tmp.replace(output / 'state.json')


def run(host, output, directory, followed_peer=None, cctv_feeds=None):
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtWidgets import QApplication
    from ddm import config

    # Set paths before importing modules which derive cache paths at import time.
    config.DATA_ROOT = str(directory)
    config.CONFIG_PATH = str(directory / 'config.json')
    from ddm import plugins, theme
    from ddm.app import MainWindow
    from ddm.on_demand_diagnostics import DiagnosticEndpoint
    from check_f1_play import drag_card
    from trial_rows import install as install_trial_rows

    main, peer, settings = selected_rooms(host / 'utils/config.json', followed_peer, cctv_feeds)
    archives = host / 'results/plugins'
    packages = {'f1_play': ROOT / 'dist/f1_play-0.2.zip', 'match_sync': archives / 'match_sync-2.1.zip',
                'm3u_live': archives / 'm3u_live-1.1.zip'}
    if peer.startswith('douyu:'):
        packages['douyu_live'] = archives / 'douyu_live-1.0.zip'
    presenter = host / 'work/match-d3d11-prototype'
    with ZipFile(packages['match_sync']) as archive:
        if all((presenter / name).is_file() and
               (presenter / name).read_bytes() == archive.read(f'match_sync/native/d3d11/{name}')
               for name in ('presenter.exe', 'mailbox.dll')):
            os.environ['DDM_MATCH_D3D11_DIR'] = str(presenter)
        else:
            os.environ.pop('DDM_MATCH_D3D11_DIR', None)
    plugins.DEFAULT_PLUGINS_DIR = str(directory / 'plugins')
    installer = plugins.PluginManager(plugins_dir=plugins.DEFAULT_PLUGINS_DIR, enabled=[])
    for plugin_id, archive in packages.items():
        if installer.install_zip(str(archive)) != plugin_id:
            raise RuntimeError(f'Could not stage {plugin_id}')
    app = QApplication([])
    app.setStyleSheet(theme.qss())
    if cctv_feeds:
        rooms = [{'room_id': key, 'uname': f'央视清流 {number} 路', 'platform': 'm3u'}
                 for key, number in zip((main, peer), cctv_feeds)]
    else:
        rooms = [{'room_id': main, 'uname': 'IPTV', 'platform': 'm3u'},
                 {'room_id': peer, 'uname': '副路', 'platform': 'douyu' if peer.startswith('douyu:') else 'bili'}]
    initial = {'plugins_enabled': list(packages), 'plugins': settings,
               'settings': {'auto_update': False, 'close_behavior': 'exit', 'default_volume': 0}}
    with ExitStack() as stack:
        for method in ('_restore_platform_accounts', 'refresh_account', 'load_room_avatars', 'refresh_status',
                       '_check_startup_update'):
            stack.enter_context(patch.object(MainWindow, method, return_value=None))
        window = MainWindow(rooms, [], layout_id='1x1', state=initial)
        window.setAttribute(Qt.WA_ShowWithoutActivating)
        window.resize(1440, 900)
        window.setWindowTitle('F1 Play · 隔离实播验收')
        window.show()
        try:
            if window.plugins.skipped:
                raise RuntimeError('Could not load all selected packages')
            if cctv_feeds:
                platform = window.plugins.platform_for(main)
                if platform is None or platform.kind != 'm3u' or window.plugins.platform_for(peer) is not platform:
                    raise RuntimeError('The installed IPTV package did not resolve both clear feeds')
                presets = {room.room_id for room in platform.room_input_presets()}
                if not {main, peer} <= presets:
                    raise RuntimeError('Selected CCTV feeds are absent from the installed IPTV preset list')
            window.sidebar.workspace_controls.entries['f1_play', 'entry'][1].click()
            owner, page, _ = window.plugins._workspace_pages.active
            if owner != 'f1_play' or page.rows:
                raise RuntimeError('Expected a fresh F1 workspace')
            if getattr(page, 'monitor_bridge', None) is None:
                raise RuntimeError('Candidate does not provide the F1 diagnostic bridge')
            bridge = page.monitor_bridge
            if page.isVisible() and not bridge.server.isListening():
                bridge.listen()
            if not bridge.server.isListening():
                raise RuntimeError('Could not start the F1 diagnostic listener')
            page.playback_probe.path = output / 'match-playback.jsonl'
            window._on_demand_diagnostics = DiagnosticEndpoint(window, str(output), str(host))
            for key in (main, peer):
                page.saved_rooms[key] = {'audible': False}
                drag_card(window, key, page)
            if (page.native_main is not page.rows.get(main) or page.native_picture.row is not page.rows[main]
                    or page.rows[main].decoder is not None or page.rows[peer].decoder is None):
                raise RuntimeError('Could not start the selected main and commentary paths')
            # Keep receive and presentation active. Block composition widgets, which
            # would otherwise allow sending chat or gifts from this diagnostic window.
            page.send_console.stack.setEnabled(False)
            page.send_console.batch_panel.setEnabled(False)
            if not page.compare.isChecked():
                page.compare.click()
            install_trial_rows(window, page, main, peer, drag_card)

            latest_status = None

            def tick():
                nonlocal latest_status
                if (output / 'STOP').is_file():
                    app.quit()
                    return
                native = page.native_picture
                card = page.comparison_panel.cards.get(peer)
                decoder = getattr(page.rows.get(peer), 'decoder', None)
                received = decoder is not None and decoder.history.bounds() is not None
                shown = card is not None and card[2].frame_key is not None and card[2].isVisible()
                playing = native.player is not None and native.player.state == 'playing' and native.position is not None
                status = playing, received, shown, bridge.server.isListening()
                if status != latest_status:
                    state(output, 'ready' if all(status) else 'running',
                          native_playing=playing, peer_has_history=received, peer_visible_frame=shown,
                          monitor_listening=status[-1], page_visible=page.isVisible())
                    latest_status = status

            timer = QTimer(window)
            timer.timeout.connect(tick)
            timer.start(1000)
            tick()
            app.exec()
            timer.stop()
        finally:
            window.close()
    state(output, 'stopped')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument('--followed-peer', help='Pair this followed live room with the only followed IPTV channel')
    sources.add_argument('--cctv-feeds', type=int, nargs=2, choices=CCTV_FEEDS, metavar=('MAIN', 'PEER'),
                         help='Use distinct IPTV Play 1.1 CCTV clear feeds (1-15, 19-28), without reading saved rooms')
    args = parser.parse_args()
    if args.cctv_feeds and args.cctv_feeds[0] == args.cctv_feeds[1]:
        parser.error('Select two different CCTV feeds as main and secondary')
    host, output = args.host.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any((output / name).exists() for name in ('STOP', 'state.json', 'match-playback.jsonl')):
        parser.error('Use a fresh evidence directory')
    # Reserve the directory before opening any network connections.
    (output / 'state.json').touch(exist_ok=False)
    state(output, 'starting')
    os.environ.update(DDM_NO_SAVE='1', DDM_F1_MONITOR='1', DDM_MATCH_DIAGNOSTICS='1', QT_QPA_PLATFORM='windows')
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(host / 'work/deps'), str(host), str(ROOT / 'tests')]
    os.environ['PATH'] = str(host) + os.pathsep + os.environ['PATH']
    # Third-party playback code can write URLs to stderr; keep only structured evidence.
    with open(os.devnull, 'w') as quiet:
        os.dup2(quiet.fileno(), 1)
        os.dup2(quiet.fileno(), 2)
        try:
            with TemporaryDirectory(prefix='f1-live-trial-', ignore_cleanup_errors=True) as folder:
                run(host, output, Path(folder), args.followed_peer, args.cctv_feeds)
        except Exception as error:
            frames = traceback.extract_tb(error.__traceback__)
            state(output, 'error', kind=type(error).__name__,
                  stack=[f'{Path(frame.filename).name}:{frame.lineno}' for frame in frames])
            return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
