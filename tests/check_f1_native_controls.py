"""Check F1 native control sync through the shipped store viewer and host player."""
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch


def exercise(plugin):
    from ddm.audio_output import linear_volume

    match = plugin.workspace
    assert match.add_room('101')
    row = match.rows['101']
    native = match.native_picture
    presentation = plugin.tools.presentation
    module = import_module(type(presentation).__module__)
    now = 10.
    players = [match.context.create_workspace_player(match.picture.video, live_rewind=True) for _ in range(2)]
    first, second = players
    cores = [SimpleNamespace(mute=False, volume=0., pause=False) for _ in players]
    for player, core in zip(players, cores):
        player.player = core

    try:
        with (patch.object(row, 'platform', SimpleNamespace(kind='m3u')),
              patch.object(native, 'row', row), patch.object(native, 'player', first),
              patch.object(module, 'monotonic', side_effect=lambda: now),
              patch.object(first, '_prop', wraps=first._prop) as read,
              patch.object(presentation, 'native_controls', wraps=presentation.native_controls) as sync):
            def tick():
                match.sync_picture(refresh_metadata=False)
            tick()
            assert sync.call_count == 1
            reads = read.call_count
            for _ in range(60):
                now += .015
                tick()
            assert sync.call_count == 1 and read.call_count == reads

            volume = (row.volume.value() + 37) % 100
            row.volume.setValue(volume)
            tick()
            assert first.player.volume == linear_volume(volume) and sync.call_count == 2
            row.audible.setChecked(not row.audible.isChecked())
            tick()
            assert first.player.mute == (not row.audible.isChecked()) and sync.call_count == 3
            row.channel.setCurrentIndex((row.channel.currentIndex() + 1) % row.channel.count())
            tick()
            assert first.audio_channel == row.channel.currentData() and sync.call_count == 4
            match._pause_picture()
            assert first.paused == row.paused == first.player.pause and sync.call_count == 5
            match._pause_picture()
            assert not first.paused and sync.call_count == 6

            first.player.volume = -1.
            first.player.mute = not first.muted
            first.set_paused(not row.paused)
            tick()
            assert first.player.volume == -1. and sync.call_count == 6
            now += 1.
            tick()
            assert first.player.volume == linear_volume(volume) and first.player.mute == first.muted
            assert first.paused == row.paused and sync.call_count == 7
            native.epoch += 1
            tick()
            assert sync.call_count == 8
            native.player = second
            tick()
            assert second.player.volume == linear_volume(volume) and second.audio_channel == row.channel.currentData()
            assert sync.call_count == 9
            native.player = None
            tick()
            assert presentation.applied_controls is None
            native.player = second
            tick()
            assert sync.call_count == 10
    finally:
        for player in players:
            player.player = None
            player.release()


if __name__ == '__main__':
    import check_f1_monitor
    with patch.object(check_f1_monitor, 'exercise', exercise):
        check_f1_monitor.main()
    print('PASS: native audio, pause, reconnection, unchanged render ticks and device drift')
