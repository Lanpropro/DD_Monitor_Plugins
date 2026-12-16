"""Local order over the canonical account list; never writes to Bilibili."""
from .models import SORT_RECENT, sort_items
from .preferences import read_preferences


class WatchOrder:
    def __init__(self, context):
        self.context = context
        self.account = None
        self.items = []
        self.keys = []
        self._manual = False
        self._sort_mode = SORT_RECENT
        self.include_finished = read_preferences(context)['order_include_finished']
        reader = getattr(context, 'setting', None)
        saved = reader('watch_order_excluded', {}) if callable(reader) else {}
        self._excluded = {
            account: {key for key in keys if isinstance(key, str)}
            for account, keys in saved.items() if isinstance(keys, list)
        } if isinstance(saved, dict) else {}

    @property
    def manual(self):
        return self._manual

    def update(self, items, account, sort_mode=SORT_RECENT):
        account = str(account or '')
        if account != self.account:
            self.account = account
            reader = getattr(self.context, 'setting', None)
            saved = reader('watch_order', {}) if callable(reader) else {}
            self.keys = list(dict.fromkeys(key for key in saved.get('keys', []) if isinstance(key, str))) if isinstance(saved, dict) and saved.get('account') == account else []
            self._manual = bool(self.keys)
        self.items = list(items)
        self._sort_mode = sort_mode
        # Keep saved keys across transient empty/loading states, prune on a real list.
        if self.items:
            ordered = sort_items(self.items, SORT_RECENT if self._manual else sort_mode)
            keys = list(dict.fromkeys(item.bvid for item in ordered))
            if self._manual:
                available = set(keys)
                existing = set(self.keys)
                new = [key for key in keys if key not in existing]
                updated = new + [key for key in self.keys if key in available]
                if updated != self.keys:
                    self.keys = updated
                    self.context.set_setting('watch_order', dict(account=self.account, keys=list(updated)))
            else:
                self.keys = keys

    def follow_gallery(self):
        if not self._manual:
            return False
        self._manual = False
        self.keys = []
        self.context.set_setting('watch_order', {})
        self.update(self.items, self.account, self._sort_mode)
        return True

    def snapshot(self, *, include_finished=None, include_excluded=False):
        if include_finished is None:
            include_finished = self.include_finished
        by_key = {item.bvid: item for item in self.items}
        excluded = () if include_excluded else self._excluded.get(self.account, ())
        return [by_key[key] for key in self.keys if key in by_key
                and key not in excluded
                and (include_finished or not by_key[key].is_finished)]

    def next_after(self, bvid):
        found = False
        excluded = self._excluded.get(self.account, ())
        for item in self.snapshot(include_finished=True, include_excluded=True):
            if found and item.bvid not in excluded and (self.include_finished or not item.is_finished):
                return item
            if item.bvid == bvid:
                found = True
        return None

    def move(self, bvid, before=None):
        keys = [item.bvid for item in self.snapshot(include_finished=True, include_excluded=True)]
        if bvid not in keys or before == bvid:
            return False
        keys.remove(bvid)
        index = keys.index(before) if before in keys else len(keys)
        keys.insert(index, bvid)
        if keys == self.keys:
            return False
        self.keys = keys
        self._manual = True
        setter = getattr(self.context, 'set_setting', None)
        if callable(setter):
            setter('watch_order', dict(account=self.account, keys=list(keys)))
        return True

    def remove(self, bvid):
        if bvid not in self.keys or bvid in self._excluded.get(self.account, ()):
            return False
        self._excluded.setdefault(self.account, set()).add(bvid)
        setter = getattr(self.context, 'set_setting', None)
        if callable(setter):
            setter('watch_order_excluded',
                   {account: sorted(keys) for account, keys in self._excluded.items()})
        return True

    def restore(self, keys, restored):
        """Insert only the restored video; keep subsequent edits to other videos."""
        if not self._manual:
            return False
        current = [item.bvid for item in self.snapshot(include_finished=True, include_excluded=True)]
        if restored not in current or restored not in keys:
            return False
        ordered = [key for key in current if key != restored]
        position = keys.index(restored)
        previous = next((key for key in reversed(keys[:position]) if key in ordered),None)
        following = next((key for key in keys[position+1:] if key in ordered),None)
        index = (ordered.index(previous)+1 if previous is not None else
                 ordered.index(following) if following is not None else len(ordered))
        ordered.insert(index,restored)
        if ordered == self.keys:
            return False
        self.keys = ordered
        self.context.set_setting('watch_order', dict(account=self.account, keys=list(ordered)))
        return True
