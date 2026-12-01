"""Local order over the canonical account list; never writes to Bilibili."""
from .preferences import read_preferences


class WatchOrder:
    def __init__(self, context):
        self.context = context
        self.account = None
        self.items = []
        self.keys = []
        self.include_finished = read_preferences(context)['order_include_finished']
        reader = getattr(context, 'setting', None)
        saved = reader('watch_order_excluded', {}) if callable(reader) else {}
        self._excluded = {
            account: {key for key in keys if isinstance(key, str)}
            for account, keys in saved.items() if isinstance(keys, list)
        } if isinstance(saved, dict) else {}

    def update(self, items, account):
        account = str(account or '')
        if account != self.account:
            self.account = account
            reader = getattr(self.context, 'setting', None)
            saved = reader('watch_order', {}) if callable(reader) else {}
            self.keys = list(dict.fromkeys(key for key in saved.get('keys', []) if isinstance(key, str))) if isinstance(saved, dict) and saved.get('account') == account else []
        self.items = list(items)
        available = {item.bvid for item in self.items}
        # Keep saved keys across transient empty/loading states, prune on a real list.
        if self.items:
            self.keys = [key for key in self.keys if key in available]
            self.keys.extend(item.bvid for item in self.items if item.bvid not in self.keys)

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
