"""Exercise MCP discovery, tool validation and the F1 Windows pipe protocol."""
import asyncio
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check():
    pid = os.getpid()
    received = []
    checked = True
    clicks = 0
    drop_panel_response = False
    trial_enabled = False

    async def reply(reader, writer):
        nonlocal checked, clicks
        try:
            message = json.loads(await reader.readline())
            received.append(message)
            command = message['command']
            if command == 'trial_row_buttons' and not trial_enabled:
                writer.write(b'{"error":"Invalid control request"}\n')
                await writer.drain()
                return
            if command == 'f1_action' and message['action'] == 'trophy':
                before = checked
                checked = message['enabled']
                if before != checked:
                    clicks += 1
                state = dict(before=before, checked=checked,
                             timing={'sequence': clicks} if before != checked else None)
            elif command == 'panel_result' and drop_panel_response:
                return
            elif command == 'panel_result':
                state = {'panel_first_paint_ms': 1}
            elif command in ('f1_probe_result', 'trial_row_buttons_result'):
                state = {'pending': False, 'observed': True}
            else:
                state = message
            writer.write(json.dumps({'state': state}).encode('ascii') + b'\n')
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    loop = asyncio.get_running_loop()
    pipes = await loop.start_serving_pipe(
        lambda: asyncio.StreamReaderProtocol(asyncio.StreamReader(), reply), rf'\\.\pipe\ddm-f1-monitor-{pid}')
    script = Path(__file__).resolve().parents[1] / 'tools/f1_monitor/server.py'
    params = StdioServerParameters(command=sys.executable, args=[str(script)])
    try:
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            listed = {tool.name for tool in (await client.list_tools()).tools}
            expected = {'list_instances', 'get_state', 'list_visible_buttons', 'get_button_timings', 'get_sources',
                        'get_crop_layout', 'get_picture_state', 'picture_action', 'crop_action', 'get_sound_calibration',
                        'start_playback_sample', 'get_playback_sample', 'set_race_toggle', 'select_source',
                        'set_main_paused', 'set_comparison_open', 'set_console_open', 'set_row_toggle',
                        'set_independent', 'probe_telemetry_panel', 'probe_telemetry_restore', 'probe_match_panel',
                        'probe_picture_panel', 'close_comparison', 'apply_trial_telemetry_crop',
                        'clear_trial_telemetry_crop', 'probe_trial_row_buttons'}
            assert listed == expected, listed ^ expected

            async def call(name, **args):
                result = await client.call_tool(name, args)
                assert not result.isError, result.content
                return json.loads(result.content[0].text)

            assert pid in (await call('list_instances'))['pids']
            count = len(received)
            assert (await client.call_tool('probe_trial_row_buttons', dict(pid=pid))).isError
            assert received[count:] == [dict(command='trial_row_buttons')]
            trial_enabled = True
            assert (await call('probe_trial_row_buttons', pid=pid))['observed']
            assert received[-2:] == [dict(command='trial_row_buttons'), dict(command='trial_row_buttons_result')]
            for name, command in [('get_state', 'f1_state'), ('get_picture_state', 'picture_state'),
                                  ('get_playback_sample', 'f1_sample_result'), ('list_visible_buttons', 'inventory'),
                                  ('get_button_timings', 'buttons')]:
                assert await call(name, pid=pid) == {'command': command}
            assert await call('start_playback_sample', pid=pid, seconds=4) == dict(command='f1_sample', seconds=4)
            assert await call('picture_action', pid=pid, action='delay', source=1, value=.5) == dict(
                command='picture_action', action='delay', source=1, value=.5)
            for action, seconds in (('replay_back', 5.), ('drag_replay', 6.), ('return_live', 0.),
                                    ('clock_open', 0.), ('clock_close', 0.)):
                assert await call('picture_action', pid=pid, action=action, value=seconds) == dict(
                    command='picture_action', action=action, source=0, value=seconds)
            assert await call('crop_action', pid=pid, action='draw', source=1, slot=2) == dict(
                command='crop_action', action='draw', source=1, slot=2)
            assert await call('get_sound_calibration', pid=pid, source=1) == dict(
                command='sound_calibration', action='state', slot=1)
            before = await call('set_race_toggle', pid=pid, control='trophy', enabled=False)
            assert before['before'] and before['timing']['sequence'] == 1
            repeated = await call('set_race_toggle', pid=pid, control='trophy', enabled=False)
            assert not repeated['checked'] and repeated['timing'] is None
            restored = await call('set_race_toggle', pid=pid, control='trophy', enabled=before['before'])
            assert restored['checked'] and restored['timing']['sequence'] == 2
            assert (await call('probe_telemetry_panel', pid=pid, panel='telemetry_menu'))['observed']
            assert received[-2:] == [dict(command='f1_action', action='telemetry_menu'),
                                     dict(command='f1_probe_result')]
            assert (await call('probe_picture_panel', pid=pid, panel='picture_fullscreen'))['observed']
            assert received[-2]['action'] == 'picture_fullscreen'
            assert (await call('apply_trial_telemetry_crop', pid=pid))['observed']
            assert received[-2]['action'] == 'telemetry_apply_trial'
            assert (await call('clear_trial_telemetry_crop', pid=pid))['action'] == 'telemetry_clear_trial'
            assert (await call('close_comparison', pid=pid))['action'] == 'comparison_close'
            assert (await call('select_source', pid=pid, control='row_main', index=1))['control'] == 'row_main'
            for control in ('picture_danmaku', 'picture_muted', 'comparison_zoom'):
                assert (await call('set_race_toggle', pid=pid, control=control, enabled=True))['action'] == control
            assert await call('probe_match_panel', pid=pid, panel='pip_volume', source=1) == dict(command='finish_panel')
            assert received[-3:] == [dict(command='probe_panel', action='pip_volume', source=1),
                                     dict(command='panel_result'), dict(command='finish_panel')]
            drop_panel_response = True
            assert (await client.call_tool('probe_match_panel', dict(pid=pid, panel='clock'))).isError
            assert received[-1] == dict(command='finish_panel')
            count = len(received)
            for name, args in [('start_playback_sample', dict(seconds=0)), ('set_row_toggle', dict(
                    source=0, control='send', checked=True)), ('picture_action', dict(action='record')),
                    ('crop_action', dict(action='remove_source'))]:
                assert (await client.call_tool(name, dict(pid=pid, **args))).isError
            assert len(received) == count
    finally:
        for pipe in pipes:
            pipe.close()
    print('PASS F1 MCP stdio discovery, scoped actions, timing propagation, panel cleanup and validation')


if __name__ == '__main__':
    asyncio.run(check())
