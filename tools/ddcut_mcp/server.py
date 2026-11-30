"""DDCut Replay's Windows stdio MCP server. All editing runs in the selected Qt instance."""
import asyncio
import base64
import json
import os
from typing import Literal

from mcp.server.fastmcp import FastMCP, Image

server = FastMCP('DDCut Replay')
PREFIX = 'DDCutReplay-mcp-'


async def request(pid, op, **fields):
    if type(pid) is not int or pid <= 0:
        raise ValueError('invalid-pid')
    async with asyncio.timeout(20):
        reader = asyncio.StreamReader(limit=16 * 1024 * 1024)
        protocol = asyncio.StreamReaderProtocol(reader)
        transport, _ = await asyncio.get_running_loop().create_pipe_connection(
            lambda: protocol, rf'\\.\pipe\{PREFIX}{pid}')
        try:
            transport.write(json.dumps(dict(op=op, **fields)).encode() + b'\n')
            line = await reader.readline()
        finally:
            transport.close()
        if not line:
            raise ValueError('instance-disconnected')
        reply = json.loads(line)
        if 'error' in reply:
            raise ValueError(reply['error'])
        return reply['result']


@server.tool()
def list_instances() -> list[int]:
    """Return PIDs of DDCut instances launched with DDCUT_REPLAY_MCP=1."""
    return sorted(int(n[len(PREFIX):]) for n in os.listdir(r'\\.\pipe')
                  if n.startswith(PREFIX) and n[len(PREFIX):].isdecimal())


@server.tool()
async def get_state(pid: int) -> dict:
    """Read the current page, indexed materials, timeline and recent background jobs."""
    return await request(pid, 'state')


@server.tool()
async def inspect_controls(pid: int) -> list[dict]:
    """List the visible page's control classes, style IDs, labels, geometry and enabled states."""
    return await request(pid, 'controls')


@server.tool()
async def capture_page(pid: int) -> Image:
    """Capture the rendered plugin workspace or its open settings window as a PNG."""
    return Image(data=base64.b64decode(await request(pid, 'snapshot')), format='png')


@server.tool()
async def capture_preview_performance(pid: int, seconds: int = 8, drag: bool = False) -> dict:
    """Measure the open review/editor for 2–30 s. Drag repeats a left-button gesture on the time ruler."""
    started = await request(pid, 'performance_start', seconds=seconds, drag=drag)
    async with asyncio.timeout(seconds + 20):
        await asyncio.sleep(seconds)
        while True:
            report = await request(pid, 'performance_result', capture_id=started['capture_id'])
            if report['status'] != 'running':
                return report
            await asyncio.sleep(.2)


@server.tool()
async def scroll_recent_materials(pid: int, delta: int, unit: Literal['notches','pixels'] = 'notches') -> dict:
    """Send a vertical wheel event to the visible recent materials grid. Negative scrolls down; offsets are in pixels."""
    return await request(pid, 'scroll_recent_materials', delta=delta, unit=unit)


@server.tool()
async def open_page(pid: int, page: Literal['home','library','projects','editor','settings','cover','inputs','tasks','close_tasks','dismiss']) -> dict:
    """Open a plugin workflow. Open home before using a closed workspace. Editor resumes or creates a project."""
    return await request(pid, 'page', page=page)


@server.tool()
async def settings_section(pid: int, category: int, section: int) -> dict:
    """Select a category and section from the zero-based catalog in get_state."""
    return await request(pid, 'settings_section', category=category, section=section)


@server.tool()
async def open_material(pid: int, index: int, mode: Literal['full','quick'] = 'full') -> dict:
    """Open an indexed material in full review, or in the overview's quick player."""
    return await request(pid, 'quick_material' if mode == 'quick' else 'material', index=index)


@server.tool()
async def import_material(pid: int, path: str) -> dict:
    """Import a local video from home or library using its absolute path. Poll state until ready."""
    return await request(pid, 'import', path=path)


@server.tool()
async def inspector_tab(pid: int, index: int) -> dict:
    """Select a review or editor inspector tab (zero-based)."""
    return await request(pid, 'tab', index=index)


@server.tool()
async def seek(pid: int, seconds: float) -> dict:
    """Seek the active review or project timeline in seconds."""
    return await request(pid, 'seek', seconds=seconds)


@server.tool()
async def select_clip(pid: int, index: int) -> dict:
    """Select a main video clip in timeline order (zero-based)."""
    return await request(pid, 'clip', index=index)


@server.tool()
async def press_control(pid: int, button: Literal['in','out','mark','add_range','create_project','play','split','save','undo','redo','export','chat_options','cut_options']) -> dict:
    """Use a visible enabled editing control. Export creates a new MP4 under the plugin's exports directory."""
    return await request(pid, 'press', button=button)


if __name__ == '__main__':
    server.run()
