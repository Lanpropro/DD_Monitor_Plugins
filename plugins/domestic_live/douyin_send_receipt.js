// Observe the official room-chat request for one background send.
(() => {
    const origin = 'https://live.douyin.com';
    if (location.origin !== origin || window.__ddmSendReceipt) return;

    let active = null;
    window.__ddmSendReceipt = {
        arm: () => { active = {clicked: false, requests: 0}; },
        read: () => active,
    };
    document.addEventListener('click', event => {
        if (active && event.isTrusted && event.target.closest?.('.webcast-chatroom___send-btn'))
            active.clicked = true;
    }, true);

    function isChat(url) {
        try {
            const target = new URL(url, location.href);
            return target.origin === origin && /^\/webcast\/room\/chat\/?$/.test(target.pathname);
        } catch {
            return false;
        }
    }

    function bodyType(mime) {
        const type = (mime || '').split(';')[0].trim().toLowerCase();
        if (!type) return 'unknown';
        if (type.includes('json')) return 'json';
        if (type === 'text/html' || type === 'application/xhtml+xml') return 'html';
        return type.startsWith('text/') ? 'text' : 'other';
    }

    function start(matches, transport) {
        if (!active || !matches || ++active.requests !== 1) return null;
        active.transport = transport;
        active.afterClick = active.clicked;
        active.bodyState = 'pending';
        return active;
    }

    function record(attempt, status, body) {
        attempt.http = status;
        if (Number.isSafeInteger(body?.status_code)) attempt.platformStatus = body.status_code;
        if (Number.isSafeInteger(body?.data?.content_self_see_status))
            attempt.selfSee = body.data.content_self_see_status;
        const id = body?.data?.msg_id_str ?? body?.data?.msg_id ?? body?.data?.message_id;
        // Never compare a rounded 64-bit JSON number with a broadcast ID.
        attempt.hasMessageId = (typeof id === 'string' || Number.isSafeInteger(id)) &&
            /^[1-9]\d{0,19}$/.test(String(id));
        if (attempt.hasMessageId) attempt.messageId = String(id);
    }

    const fetch = window.fetch;
    window.fetch = function (input, ...args) {
        const pending = Reflect.apply(fetch, this, [input, ...args]);
        const attempt = active && start(isChat(input?.url ?? input), 'fetch');
        if (attempt) pending.then(response => {
            attempt.http = response.status;
            const mime = response.headers.get('content-type');
            attempt.bodyType = bodyType(mime);
            attempt.redirected = response.redirected;
            if (mime?.includes('json'))
                return response.clone().json().then(body => {
                    record(attempt, response.status, body);
                    attempt.bodyState = 'parsed';
                }, () => { attempt.bodyState = 'invalid'; });
            attempt.bodyState = response.headers.get('content-length') === '0' ? 'empty' : 'skipped';
        }).catch(() => {
            attempt.http ??= 0;
            attempt.bodyState = 'unavailable';
        });
        return pending;
    };

    const targets = new WeakMap();
    const xhr = XMLHttpRequest.prototype;
    const open = xhr.open, send = xhr.send;
    xhr.open = function (...args) {
        const result = Reflect.apply(open, this, args);
        targets.set(this, isChat(args[1]));
        return result;
    };
    xhr.send = function (...args) {
        const attempt = start(targets.get(this), 'xhr');
        if (attempt) this.addEventListener('loadend', () => {
            let body;
            try {
                if (this.responseType === 'json') {
                    body = this.response;
                    attempt.bodyState = body == null ? 'unavailable' : 'parsed';
                } else if (!this.responseType || this.responseType === 'text') {
                    if (this.responseText) {
                        body = JSON.parse(this.responseText);
                        attempt.bodyState = 'parsed';
                    } else attempt.bodyState = 'empty';
                } else attempt.bodyState = 'skipped';
            } catch {
                attempt.bodyState = 'invalid';
            }
            record(attempt, this.status, body);
            attempt.bodyType = bodyType(this.getResponseHeader?.('content-type'));
            if (this.responseURL) attempt.finalChat = isChat(this.responseURL);
        }, {once: true});
        return Reflect.apply(send, this, args);
    };
})();
