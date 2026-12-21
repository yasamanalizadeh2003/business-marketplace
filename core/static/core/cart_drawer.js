/*
 * پنجره‌ی سبد خرید و نشان تعداد کالاها روی دکمه‌ی سبد.
 * بدون Alpine نوشته شده تا اگر CDN در دسترس نبود هم کار کند.
 * دکمه‌هایی که data-cart-open دارند پنجره را باز می‌کنند؛ بدون جاوااسکریپت همان لینک صفحه‌ی سبد است.
 */
(function () {
    const drawer = document.getElementById('cart-drawer');
    if (!drawer) return;

    const content = drawer.querySelector('[data-drawer-content]');
    const csrfInput = drawer.querySelector('input[name="csrfmiddlewaretoken"]');
    const loadingHtml = '<p class="cs-drawer-loading">در حال بارگذاری…</p>';
    let lastFocus = null;

    function setCount(count) {
        const value = Number(count) || 0;
        document.querySelectorAll('[data-cart-count]').forEach(function (badge) {
            badge.textContent = value.toLocaleString('en-US');
            badge.hidden = value <= 0;
        });
    }

    async function refresh() {
        try {
            const response = await fetch(drawer.dataset.url, {
                credentials: 'same-origin',
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
            });
            content.innerHTML = await response.text();
            const body = content.querySelector('[data-cart-total-items]');
            if (body) setCount(body.dataset.cartTotalItems);
        } catch (error) {
            content.innerHTML = '<p class="cs-drawer-loading">ارتباط با سرور برقرار نشد. دوباره تلاش کنید.</p>';
        }
    }

    function open(event) {
        if (event) event.preventDefault();
        lastFocus = document.activeElement;
        drawer.hidden = false;
        document.documentElement.classList.add('cs-lock');
        content.innerHTML = loadingHtml;
        refresh();
        const closeButton = drawer.querySelector('.cs-drawer-close');
        if (closeButton) closeButton.focus();
    }

    function close() {
        drawer.hidden = true;
        document.documentElement.classList.remove('cs-lock');
        if (lastFocus && lastFocus.focus) lastFocus.focus();
    }

    document.addEventListener('click', function (event) {
        if (event.target.closest('[data-cart-open]')) {
            open(event);
            return;
        }
        if (!drawer.hidden && (event.target === drawer || event.target.closest('[data-drawer-close]'))) {
            close();
        }
    });

    document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape' && !drawer.hidden) close();
    });

    content.addEventListener('click', async function (event) {
        const button = event.target.closest('[data-drawer-step]');
        if (!button) return;

        const item = button.closest('[data-drawer-item]');
        const quantity = Math.max((Number(item.dataset.quantity) || 0) + Number(button.dataset.drawerStep), 0);
        const error = item.querySelector('[data-drawer-error]');
        item.querySelectorAll('button').forEach(function (b) { b.disabled = true; });

        try {
            const response = await fetch(item.dataset.updateUrl, {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'X-CSRFToken': csrfInput ? csrfInput.value : '',
                    'Accept': 'application/json',
                    'X-Requested-With': 'XMLHttpRequest',
                },
                body: new URLSearchParams({ quantity: String(quantity) }),
            });
            let result = {};
            try { result = await response.json(); } catch (ignored) { /* پاسخ غیر JSON */ }

            if (!response.ok || result.success === false) {
                throw new Error(result.message || 'تغییر تعداد انجام نشد.');
            }

            document.dispatchEvent(new CustomEvent('cart:changed', { detail: result }));
            await refresh();
        } catch (problem) {
            if (error) {
                error.textContent = problem.message || 'ارتباط با سرور برقرار نشد.';
                error.hidden = false;
            }
            item.querySelectorAll('button').forEach(function (b) { b.disabled = false; });
        }
    });

    document.addEventListener('cart:changed', function (event) {
        if (event.detail && event.detail.total_items !== undefined) setCount(event.detail.total_items);
    });

    window.charsooCart = { open: open, close: close, refresh: refresh, setCount: setCount };
})();
