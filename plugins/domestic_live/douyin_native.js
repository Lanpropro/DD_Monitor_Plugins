// Inspect the official input and use browser editing as a fallback for an empty editor.
(task, action) => {
    if (task.documentEpoch && window.__ddmChatEpoch !== task.documentEpoch)
        return {ready: false, reason: 'page'};
    if (window.__ddmChatCancelled) return {error: 'cancelled_before_send'};
    if (location.origin !== 'https://live.douyin.com')
        return location.href === 'about:blank' ? {ready: false, reason: 'page'} : {error: 'wrong_room_page'};
    if (location.pathname.replace(/\/$/, '') !== '/' + task.webRid) return {error: 'wrong_room_page'};
    const visible = element => {
        const rect = element.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0 && getComputedStyle(element).visibility !== 'hidden';
    };
    const loginRequired = [...document.querySelectorAll('button, a, [role="button"], [class*="login" i]')]
        .some(element => element.textContent.trim() === '请登录后进入直播间' && visible(element));
    if (action === 'receipt') {
        const statuses = [];
        for (const entry of performance.getEntriesByType('resource')) {
            if (entry.startTime < task.after || !entry.responseStatus) continue;
            const url = new URL(entry.name, location.origin);
            if (url.origin === location.origin && url.pathname.replace(/\/$/, '') === '/webcast/room/chat')
                statuses.push(entry.responseStatus);
        }
        return {statuses, loginRequired, officialReceipt: window.__ddmSendReceipt?.read()};
    }
    if (loginRequired) return {ready: false, reason: 'login_required'};
    const room = window.__STORE__?.roomStore?.roomInfo?.roomId;
    const uid = window.__STORE__?.userStore?.userInfo?.id_str;
    if (!/^[1-9]\d{0,19}$/.test(String(room)))
        return {ready: false, reason: document.readyState === 'loading' ? 'page' : 'context'};
    if (String(room) !== task.roomId) return {error: 'wrong_room_session'};
    if (!/^[1-9]\d{0,19}$/.test(String(uid))) return {ready: false, reason: 'identity'};
    if (String(uid) !== task.senderUid) return {error: 'account_mismatch'};
    // Deferred scripts must finish, but a slow image or video must not block an interactive chat.
    const domComplete = document.readyState === 'complete';
    if ((!domComplete && (document.readyState !== 'interactive' ||
            !performance.getEntriesByType('navigation')[0]?.domContentLoadedEventEnd)) ||
            typeof window.__ddmSendReceipt?.arm !== 'function' || typeof window.__ddmSendReceipt?.read !== 'function')
        return {ready: false, reason: 'chat_init'};
    const waiting = state => ({ready: false, reason: 'editor', editorState: state});
    const candidates = document.querySelectorAll('#chatInput [contenteditable="true"],#chatInput textarea');
    if (!candidates.length) return waiting(document.querySelector('#chatInput') ? 'unmounted' : 'no_chat');
    const editors = [...candidates].filter(visible);
    if (!editors.length) return waiting('hidden');
    if (editors.length !== 1) return {error: 'ambiguous_editor'};
    const editor = editors[0];
    if (editor.disabled || editor.getAttribute('aria-disabled') === 'true') return waiting('disabled');
    if (editor.readOnly || editor.getAttribute('aria-readonly') === 'true') return waiting('readonly');
    const content = editor.cloneNode(true);
    let ignoredZeroNodes = 0;
    // The official editor renders U+200B in empty nodes and marked line endings.
    // Keep unmarked characters and any marked node containing real text intact.
    for (const node of content.querySelectorAll('[data-zero-space],[data-string][data-enter]')) {
        if (node.textContent === '\u200b') {
            node.remove();
            ignoredZeroNodes++;
        }
    }
    const text = editor.tagName === 'TEXTAREA' ? editor.value : content.textContent;
    if (action === 'verify' || action === 'insert') {
        if (window.__ddmNativeInput !== editor || document.activeElement !== editor) return {error: 'input_focus_lost'};
        if (!text) {
            if (action === 'insert') {
                return {ready: false, reason: 'input_empty',
                        inserted: document.execCommand('insertText', false, task.text)};
            }
            return {ready: false, reason: 'input_empty'};
        }
        if (text !== task.text) return {error: 'input_mismatch'};
        const button = editor.closest('#chatInput')?.querySelector('.webcast-chatroom___send-btn');
        if (!button || !visible(button) || button.disabled || button.getAttribute('aria-disabled') === 'true')
            return {ready: false, reason: 'button_unavailable'};
        const bounds = button.getBoundingClientRect();
        const x = bounds.left + bounds.width / 2, y = bounds.top + bounds.height / 2;
        if (!button.contains(document.elementFromPoint(x, y)))
            return {ready: false, reason: 'button_unavailable'};
        window.__ddmSendReceipt?.arm();
        return {ready: true, domComplete, buttonX: x, buttonY: y, observedAt: performance.now()};
    }
    if (text) {
        const count = pattern => (text.match(pattern) || []).length;
        return {error: 'official_draft_exists', draft_shape: {
            raw_length: (editor.tagName === 'TEXTAREA' ? editor.value : editor.textContent).length,
            read_length: text.length, rendered_length: (editor.innerText || '').length,
            zero_nodes: editor.querySelectorAll('[data-zero-space]').length,
            ignored_zero_nodes: ignoredZeroNodes,
            string_nodes: editor.querySelectorAll('[data-string]').length,
            enter_nodes: editor.querySelectorAll('[data-enter]').length,
            br_nodes: editor.querySelectorAll('br').length,
            placeholder: Number(editor.hasAttribute('data-placeholder')),
            lf: count(/\n/g), cr: count(/\r/g), tab: count(/\t/g), space: count(/ /g),
            nbsp: count(/\u00a0/g), zwsp: count(/\u200b/g), bom: count(/\ufeff/g),
            other: text.replace(/[\n\r\t \u00a0\u200b\ufeff]/g, '').length
        }};
    }
    if (action === 'focus') {
        if (window.__ddmEditorCandidate !== editor) {
            window.__ddmEditorCandidate = editor;
            return waiting('replaced');
        }
        editor.focus();
        window.__ddmNativeInput = editor;
        if (document.activeElement !== editor) return {error: 'input_focus_lost'};
    } else {
        window.__ddmEditorCandidate = editor;
    }
    return {ready: true};
}
