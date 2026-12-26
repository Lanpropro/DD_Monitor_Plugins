"""Streamlink adapter for public CHZZK live HLS, excluding rewind streams."""
from streamlink.plugins.chzzk import Chzzk
from streamlink.stream.hls import HLSStream

from ddm import plugins as api


class LiveChzzk(Chzzk):
    def _get_live(self, channel_id):
        result, data = self._api.get_live_detail(channel_id)
        if result != "success":
            raise RuntimeError("CHZZK 直播信息获取失败")
        if data is None or data[1] != "OPEN":
            raise RuntimeError("CHZZK 频道尚未开播")
        media, _, self.id, self.author, self.category, self.title, adult, _ = data
        if media is None:
            if adult:
                raise api.LoginRequiredError("CHZZK 此直播需要登录及年龄验证，请在官网观看")
            raise RuntimeError("CHZZK 未提供公开直播流")
        # The host consumes URLs, not Streamlink readers. Rewind streams require
        # reader-specific segment signing; use the live HLS even with time machine enabled.
        for media_id, protocol, path in media:
            if media_id == "HLS" and protocol == "HLS":
                yield from HLSStream.parse_variant_playlist(self.session, path).items()
                return
