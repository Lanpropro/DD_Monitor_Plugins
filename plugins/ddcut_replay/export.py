"""Write a replay snapshot using the host's recording directory and container."""
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from ddm.recording_output import output_path


def export_snapshot(snapshot, launch, directory, name, format, min_free_bytes):
    folder = Path(directory).expanduser()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        suffix = format if format in ('mp4', 'mkv', 'mov', 'ts') else 'mp4'
        working_bytes = snapshot.size * (1 if suffix == 'ts' else 2)
        if shutil.disk_usage(folder).free < working_bytes + min_free_bytes:
            raise OSError('录像目录可用空间不足')
        destination = output_path(folder, f'{name} 即时回放', suffix)
        with TemporaryDirectory(dir=folder, prefix='.ddcut-export-') as temporary:
            source = Path(temporary) / 'replay.ts'
            with source.open('wb') as stream:
                snapshot.write_to(stream)
            snapshot.close()

            result = source
            if suffix != 'ts':
                result = Path(temporary) / f'output.{suffix}'
                command = ['-nostdin', '-hide_banner', '-loglevel', 'error', '-i', str(source),
                           '-map', '0:v:0', '-map', '0:a:0?', '-c', 'copy']
                if suffix in ('mov', 'mp4'):
                    command.extend(['-movflags', '+faststart'])
                child = launch([*command, str(result)], stdout=subprocess.DEVNULL)
                if child.wait() != 0 or not result.is_file() or not result.stat().st_size:
                    raise OSError(f'无法保存为 {suffix.upper()}，可在录像设置中改用 TS 或 MKV')
            # Both locations use the configured destination volume. Publish only
            # the finished file and let a later export choose a fresh name.
            result.rename(destination)
        return destination
    finally:
        snapshot.close()
