"""YouTube platform entry and legacy live-only Streamlink parser."""
from streamlink.plugins.youtube import YouTube

from ddm.global_danmaku import page_json
from . import youtube_oauth, youtube_rooms
from .public_live import PublicLivePlatform


class LiveYouTube(YouTube):
    def _get_res(self, url):
        response = super()._get_res(url)
        player = page_json(response.text, "ytInitialPlayerResponse")
        details = player.get("videoDetails", {})
        broadcast = player.get("microformat", {}).get("playerMicroformatRenderer", {}).get("liveBroadcastDetails", {})
        if details.get("isLiveContent") is False or not (details.get("isLive") or broadcast.get("isLiveNow")):
            raise ValueError("YouTube broadcast is not currently live")
        return response


class YouTubePlatform(PublicLivePlatform):
    kind = "youtube"
    label = "YouTube"
    room_input_hint = "YouTube 视频或直播链接"
    hosts = ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be")
    origin = "https://www.youtube.com/"
    parser = LiveYouTube
    image_hosts = ("ytimg.com", "ggpht.com", "googleusercontent.com")

    oauth_provider = "youtube"
    browser_login_url = "https://www.youtube.com/signin"
    browser_cookie_domains = ("youtube.com", "google.com")

    def __init__(self):
        super().__init__()
        self._premieres = {}

    def browser_account_info(self, session, cancelled):
        from . import youtube_accounts as web_accounts
        return web_accounts.youtube_account(session, cancelled)

    def browser_follow_rooms(self, session, cancelled):
        from . import youtube_accounts as web_accounts
        return web_accounts.youtube_follows(session, cancelled)

    def account_info(self, session, cancelled):
        return youtube_oauth.account_info(self, session, cancelled)

    def follow_rooms(self, session, cancelled):
        return youtube_oauth.follow_rooms(self, session, cancelled)

    def normalize(self, room_id):
        return youtube_rooms.normalize(room_id, self.hosts)

    def room_url(self, room_id):
        canonical = self.normalize(room_id)
        return youtube_rooms.room_url(self, self._premieres.get(canonical, canonical))

    def room_info(self, room_id):
        return youtube_rooms.room_info(self, room_id)
