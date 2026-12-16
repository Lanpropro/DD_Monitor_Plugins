"""Windows stdio MCP for an opt-in F1 Play diagnostic workspace."""
import asyncio
import json
import os
from typing import Literal

from mcp.server.fastmcp import FastMCP


server = FastMCP('F1 Play diagnostics')
PREFIX = 'ddm-f1-monitor-'


async def request(pid, command, **fields):
    if type(pid) is not int or pid <= 0:
        raise ValueError('Invalid diagnostic process ID')
    reader = asyncio.StreamReader(limit=1024 * 1024)
    protocol = asyncio.StreamReaderProtocol(reader)
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(8):
            transport, _ = await loop.create_pipe_connection(
                lambda: protocol, rf'\\.\pipe\{PREFIX}{pid}')
            try:
                transport.write(json.dumps(dict(command=command, **fields)).encode('ascii') + b'\n')
                line = await reader.readline()
            finally:
                transport.close()
    except TimeoutError as error:
        raise ValueError('F1 diagnostic request timed out. Read state before retrying an action.') from error
    except PermissionError as error:
        raise ValueError('Windows denied access to the F1 diagnostic process.') from error
    except OSError as error:
        raise ValueError('F1 diagnostic workspace is unavailable. Refresh list_instances.') from error
    if not line:
        raise ValueError('F1 workspace disconnected before replying')
    response = json.loads(line)
    if 'error' in response:
        raise ValueError(response['error'])
    return response['state']


@server.tool()
def list_instances() -> dict:
    """List open opt-in F1 Play diagnostic workspaces on Windows."""
    return {'pids': sorted(int(name[len(PREFIX):]) for name in os.listdir('//./pipe/')
                           if name.startswith(PREFIX) and name[len(PREFIX):].isdigit())}


@server.tool()
async def get_state(pid: int) -> dict:
    """Read source selection, playback and control states for comparison and restoration."""
    return await request(pid, 'f1_state')


@server.tool()
async def list_visible_buttons(pid: int) -> dict:
    """Inventory visible buttons by code role and availability."""
    return await request(pid, 'inventory')


@server.tool()
async def get_button_timings(pid: int) -> dict:
    """Read recent actual button events with available handler and paint timings."""
    return await request(pid, 'buttons')


@server.tool()
async def get_sources(pid: int) -> dict:
    """Read sync and admission status by zero-based source slot."""
    return await request(pid, 'sources')


@server.tool()
async def get_crop_layout(pid: int) -> dict:
    """Read existing picture-in-picture slots and normalized source rectangles."""
    return await request(pid, 'crops')


@server.tool()
async def get_picture_state(pid: int) -> dict:
    """Read current master, per-source controls, and picture panel states for restoration."""
    return await request(pid, 'picture_state')


@server.tool()
async def picture_action(pid: int, action: Literal['select_main', 'delay', 'volume', 'info', 'info_close', 'reload',
                                                  'replay_back', 'drag_replay', 'return_live', 'clock_open', 'clock_close'],
                         source: int = 0, value: float = 0) -> dict:
    """Operate a picture control. replay_back uses seconds behind live on the native main's replay bar."""
    return await request(pid, 'picture_action', action=action, source=source, value=value)


@server.tool()
async def crop_action(pid: int, action: Literal['open', 'add', 'draw', 'apply', 'cancel', 'edit', 'close', 'layout'],
                      source: int = 0, slot: int = 0) -> dict:
    """Open and edit crop slots, draw a trial rectangle, apply, cancel, arrange or close."""
    return await request(pid, 'crop_action', action=action, source=source, slot=slot)


@server.tool()
async def get_sound_calibration(pid: int, source: int) -> dict:
    """Read competition sound calibration status for a source slot."""
    return await request(pid, 'sound_calibration', action='state', slot=source)


@server.tool()
async def probe_trial_row_buttons(pid: int) -> dict:
    """Once per temporary live_trial viewer, exercise source-row buttons and restore the two playing rooms."""
    await request(pid, 'trial_row_buttons')
    async with asyncio.timeout(55):
        while True:
            await asyncio.sleep(.25)
            result = await request(pid, 'trial_row_buttons_result')
            if not result['pending']:
                return result


@server.tool()
async def start_playback_sample(pid: int, seconds: int) -> dict:
    """Start a 1–60 second sample in the diagnostic workspace."""
    if not 1 <= seconds <= 60:
        raise ValueError('Sample duration must be between 1 and 60 seconds')
    return await request(pid, 'f1_sample', seconds=seconds)


@server.tool()
async def get_playback_sample(pid: int) -> dict:
    """Poll the most recently started workspace sample."""
    return await request(pid, 'f1_sample_result')


@server.tool()
async def set_race_toggle(pid: int, control: Literal['trophy', 'automatic', 'telemetry_enhance', 'picture_danmaku',
                                                     'picture_muted', 'comparison_zoom'], enabled: bool) -> dict:
    """Set an F1 disclosure, enhancement, overlay, mute or comparison zoom to the requested state."""
    return await request(pid, 'f1_action', action=control, enabled=enabled)


@server.tool()
async def select_source(pid: int, control: Literal['main', 'row_main', 'telemetry_source'], index: int) -> dict:
    """Select a master by combo index or source-row button, or choose an existing telemetry source."""
    return await request(pid, 'f1_select', control=control, index=index)


@server.tool()
async def set_main_paused(pid: int, paused: bool) -> dict:
    """Exercise the pause button when the main picture differs from the requested state."""
    return await request(pid, 'pause_picture', paused=paused)


@server.tool()
async def set_comparison_open(pid: int, opened: bool) -> dict:
    """Open or close the comparison panel through its button."""
    return await request(pid, 'comparison', opened=opened)


@server.tool()
async def set_console_open(pid: int, panel: Literal['playback', 'comments', 'sender'], opened: bool) -> dict:
    """Open or close one console section through its visible control."""
    return await request(pid, 'console', panel=panel, opened=opened)


@server.tool()
async def set_row_toggle(pid: int, source: int, control: Literal['audio', 'left', 'right', 'chat', 'assist'],
                         checked: bool) -> dict:
    """Set a visible source-row control, preserving the previous state in the response."""
    return await request(pid, 'row_toggle', source=source, control=control, checked=checked)


@server.tool()
async def set_independent(pid: int, source: int, enabled: bool) -> dict:
    """Use the independent-playback handler for a secondary source slot."""
    return await request(pid, 'independent', source=source, enabled=enabled)


async def finished_probe(pid, action):
    await request(pid, 'f1_action', action=action)
    async with asyncio.timeout(12):
        while True:
            await asyncio.sleep(.08)
            result = await request(pid, 'f1_probe_result')
            if not result['pending']:
                return result


@server.tool()
async def probe_telemetry_panel(pid: int, panel: Literal['telemetry_menu', 'telemetry_crop', 'telemetry_zoom']) -> dict:
    """Open an F1 telemetry menu, selector or zoom view and wait for its automatic dismissal."""
    return await finished_probe(pid, panel)


@server.tool()
async def probe_picture_panel(pid: int, panel: Literal['picture_fullscreen', 'picture_danmaku_settings']) -> dict:
    """Exercise fullscreen or danmaku settings and wait for the diagnostic view to return."""
    return await finished_probe(pid, panel)


@server.tool()
async def close_comparison(pid: int) -> dict:
    """Click the comparison panel's own close control. The comparison toggle can reopen it."""
    return await request(pid, 'f1_action', action='comparison_close')


@server.tool()
async def apply_trial_telemetry_crop(pid: int) -> dict:
    """Draw and confirm a trial rectangle on an actual current secondary frame in the selector."""
    return await finished_probe(pid, 'telemetry_apply_trial')


@server.tool()
async def clear_trial_telemetry_crop(pid: int) -> dict:
    """Clear only a manual selection created by the current diagnostic trial."""
    return await request(pid, 'f1_action', action='telemetry_clear_trial')


@server.tool()
async def probe_telemetry_restore(pid: int) -> dict:
    """Exercise the automatic-telemetry button and restore the previous manual selection."""
    return await request(pid, 'f1_action', action='telemetry_restore')


@server.tool()
async def probe_match_panel(pid: int, panel: Literal['plugin_settings', 'pip', 'pip_volume', 'region', 'clock'],
                            source: int = 0) -> dict:
    """Open one Match Sync panel, wait for its first paint and dismiss it."""
    await request(pid, 'probe_panel', action=panel, source=source)
    deadline = asyncio.get_running_loop().time() + 3
    try:
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(.08)
            if 'panel_first_paint_ms' in await request(pid, 'panel_result'):
                break
    finally:
        result = await request(pid, 'finish_panel')
    return result


if __name__ == '__main__':
    server.run(transport='stdio')
