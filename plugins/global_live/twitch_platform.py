"""Twitch platform entry and routing between web and OAuth accounts."""
from streamlink.plugins.twitch import Twitch

from . import twitch_oauth, twitch_rooms
from .public_live import PublicLivePlatform
from .public_http import image_url, public_request, requests  # Host compatibility exports.


class TwitchPlatform(PublicLivePlatform):
    kind = "twitch"
    oauth_provider = "twitch"
    label = "Twitch"
    room_input_hint = "Twitch 频道链接"
    hosts = ("twitch.tv", "www.twitch.tv", "m.twitch.tv", "player.twitch.tv")
    origin = "https://www.twitch.tv/"
    parser = Twitch
    account_login_url = "https://www.twitch.tv/login"
    account_cookie_domain = "twitch.tv"
    follow_login_url = "https://www.twitch.tv/directory/following/channels"
    follow_cookie_domain = "twitch.tv"
    browser_login_url = "https://www.twitch.tv/login"
    browser_cookie_domains = ("twitch.tv",)

    def browser_account_info(self, session, cancelled):
        from . import twitch_accounts as web_accounts
        return web_accounts.twitch_account(session, cancelled)

    def browser_follow_rooms(self, session, cancelled):
        from . import twitch_accounts as web_accounts
        return web_accounts.twitch_follows(session, cancelled)

    def _authorization(self, session):
        return twitch_oauth.authorization(session)

    def account_info(self, session, cancelled) -> dict:
        return twitch_oauth.account_info(self, session, cancelled)

    def follow_rooms(self, session, cancelled) -> list:
        return twitch_oauth.follow_rooms(self, session, cancelled)

    def normalize(self, room_id):
        return twitch_rooms.normalize(room_id, self.hosts)

    def room_url(self, room_id):
        return self.origin + self.normalize(room_id).split(":", 1)[1]

    def room_info(self, room_id):
        return twitch_rooms.room_info(self, room_id)
