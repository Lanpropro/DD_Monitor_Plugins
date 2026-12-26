"""H.264 playlist inspection and selection without retaining stream URLs."""
import zlib

from streamlink.stream.hls import HLSStream

from ddm.auto_quality import AUTO_QUALITY


def quality_streams(streams):
    options = []
    for name, stream in streams.items():
        if name in ("best", "worst") or not isinstance(stream, HLSStream):
            continue
        master = stream.multivariant
        playlist = next((item for item in master.playlists if item.uri == stream.to_url()), None) if master else None
        info = playlist.stream_info if playlist else None
        resolution = info.resolution if info else None
        if not resolution or not any(codec.startswith(("avc1", "avc3")) for codec in info.codecs):
            continue
        width, height = resolution.width, resolution.height
        fps = info.framerate or 0
        desc = f"{name} · {width}x{height}" + (f" · {fps:g}fps" if fps else "")
        options.append({"key": name, "desc": desc, "label": name,
                        "pixels": width * height, "fps": fps, "bandwidth": info.bandwidth or 0})
    options.sort(key=lambda item: (item["pixels"], item["fps"], item["bandwidth"]), reverse=True)
    for index, item in enumerate(options):
        item["qn"] = 10000 if index == 0 else 5000000 + (zlib.crc32(item["key"].encode()) & 0xFFFFFF)
    return options


def select_quality(options, quality, preview):
    if preview or quality == AUTO_QUALITY:
        return options[-1]
    return next((item for item in options if item["qn"] == quality), options[0])
