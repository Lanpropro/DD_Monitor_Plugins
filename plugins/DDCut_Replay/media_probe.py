"""Local metadata for hosts that ship PyAV but no standalone ffprobe."""


def inspect_local(inputs):
    try:
        import av
    except ImportError as error:
        raise RuntimeError('缺少媒体探测组件。请修复本体安装，或将 ffprobe 放在 FFmpeg 旁边。录像目录无需移动。') from error

    # These are the same local VOD and concat inputs created by media.export_clip.
    demuxer = inputs[1] if inputs[0] == '-f' else None
    options = {'protocol_whitelist': 'file,crypto'}
    if demuxer == 'hls':
        options['allowed_extensions'] = 'ALL'
    elif demuxer == 'concat':
        options['safe'] = '0'
    streams = []
    with av.open(str(inputs[-1]), format=demuxer, options=options, timeout=30) as container:
        for stream in container.streams:
            if stream.type not in ('video', 'audio'):
                continue
            codec = stream.codec_context
            row = dict(codec_type=stream.type, codec_name=codec.name)
            if stream.type == 'video':
                rate = stream.average_rate or stream.base_rate
                aspect = stream.sample_aspect_ratio
                row.update(width=codec.width, height=codec.height, tags=stream.metadata,
                           avg_frame_rate=f'{rate.numerator}/{rate.denominator}' if rate else None,
                           sample_aspect_ratio=f'{aspect.numerator}:{aspect.denominator}' if aspect else None)
            else:
                row.update(sample_rate=str(codec.sample_rate), channels=codec.channels)
            streams.append(row)
        duration = (container.duration or 0) / av.time_base
    return {'format': {'duration': duration}, 'streams': streams}
