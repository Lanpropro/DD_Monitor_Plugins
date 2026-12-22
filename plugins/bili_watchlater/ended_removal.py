"""End-card actions for the local order and the signed-in watch-later list."""
from PySide6.QtWidgets import QMenu


class EndedRemovalMenu(QMenu):
    def __init__(self, owner, binding, card):
        super().__init__(card)
        self.owner = owner
        self.binding = binding
        self.button = card.remove_button
        self.button.clicked.connect(self.open_menu)
        self.setToolTipsVisible(True)

    def can_offer(self):
        binding = self.binding
        return (not self.owner._shutting_down and binding.state == 'ended'
                and self.owner._bindings.get(binding.bvid) is binding
                and binding.part + 1 >= binding.item.parts
                and (binding.tile.room or {}).get('watchlater_bvid') == binding.bvid)

    def open_menu(self):
        if not self.can_offer():
            return
        page = self.owner._ensure_page()
        if page is None:
            return
        self.clear()
        generation = page._generation
        bvid = self.binding.bvid
        order = self.owner.watch_order

        def current():
            return (self.can_offer() and self.owner.page is page and not page.list_controller.closing
                    and page._generation == generation)

        def find_item():
            return next((item for item in page.items_snapshot() if item.bvid == bvid), None)

        def remove_local():
            if not current() or not any(entry.bvid == bvid for entry in order.items):
                return
            if self.owner.order_sidebar is not None:
                self.owner.order_sidebar.remove(bvid)
            elif order.remove(bvid):
                self.owner._watch_order_changed()

        def remove_account():
            if current() and (item := find_item()) is not None:
                page.remove_from_wall(item)

        item = find_item()
        local = self.addAction("从本机播放列表移除", remove_local)
        local.setToolTip("保留 B 站稍后再看中的视频")
        local.setEnabled(any(
            entry.bvid == bvid for entry in order.snapshot(include_finished=True)
        ))
        undo = page.removal_undo
        if item is not None:
            action = self.addAction("从 B 站稍后再看删除", remove_account)
            reason = page._remove_reason(item)
            action.setEnabled(not reason)
            action.setToolTip(reason or "同时从本机播放列表移除")
        elif bvid in undo.entries:
            self.addAction("撤回删除，恢复到 B 站稍后再看", lambda: current() and undo.undo(bvid))
        else:
            self.addAction("刷新稍后再看", lambda: current() and page.refresh_from_wall())
        self.popup(self.button.mapToGlobal(self.button.rect().bottomLeft()))
