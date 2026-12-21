/*
 * منوی اعلان‌های هدر: با کلیک روی زنگوله، آخرین اعلان‌ها زیر آن باز می‌شود.
 * بدون جاوااسکریپت، زنگوله همان لینک صفحه‌ی کامل اعلان‌هاست.
 */
(function () {
    'use strict';

    const bell = document.querySelector('[data-notif-toggle]');
    const menu = document.getElementById('notif-menu');

    if (!bell || !menu) {
        return;
    }

    const content = menu.querySelector('[data-notif-content]');
    const csrfInput = menu.querySelector('input[name="csrfmiddlewaretoken"]');
    let loading = false;

    function setBadge(count) {
        document.querySelectorAll('[data-notif-count]').forEach(function (badge) {
            badge.textContent = count;
            badge.hidden = !count;
        });
    }

    function isOpen() {
        return !menu.hidden;
    }

    function close() {
        menu.hidden = true;
        bell.setAttribute('aria-expanded', 'false');
    }

    function load() {
        if (loading) {
            return;
        }

        loading = true;
        content.innerHTML = '<p class="cs-notif-loading">در حال بارگذاری…</p>';

        fetch(menu.dataset.url, {
            credentials: 'same-origin',
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
        })
            .then(function (response) {
                if (!response.ok) {
                    throw new Error('load failed');
                }
                return response.text();
            })
            .then(function (html) {
                content.innerHTML = html;
            })
            .catch(function () {
                content.innerHTML = '<p class="cs-notif-loading">اعلان‌ها بارگذاری نشد. <a href="' + bell.getAttribute('href') + '">صفحه‌ی اعلان‌ها</a></p>';
            })
            .finally(function () {
                loading = false;
            });
    }

    function open() {
        menu.hidden = false;
        bell.setAttribute('aria-expanded', 'true');
        load();
    }

    bell.addEventListener('click', function (event) {
        event.preventDefault();

        if (isOpen()) {
            close();
        } else {
            open();
        }
    });

    menu.addEventListener('click', function (event) {
        const readAll = event.target.closest('[data-notif-readall]');

        if (!readAll) {
            return;
        }

        readAll.disabled = true;

        const body = new FormData();
        body.append('csrfmiddlewaretoken', csrfInput ? csrfInput.value : '');

        fetch(readAll.dataset.url, {
            method: 'POST',
            body: body,
            credentials: 'same-origin',
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
        })
            .then(function (response) {
                if (!response.ok) {
                    throw new Error('failed');
                }
                setBadge(0);
                load();
            })
            .catch(function () {
                readAll.disabled = false;
            });
    });

    document.addEventListener('click', function (event) {
        if (isOpen() && !menu.contains(event.target) && !bell.contains(event.target)) {
            close();
        }
    });

    document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape' && isOpen()) {
            close();
            bell.focus();
        }
    });
})();
