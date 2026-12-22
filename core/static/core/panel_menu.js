/*
 * منوی کناری کشویی پنل‌ها (مدیریت، فروشنده و خریدار).
 * دسکتاپ: دکمه منو را جمع یا باز می‌کند. انتخاب در کوکی می‌ماند و سرور صفحه‌ی بعد را
 *         از همان اول با همان حالت می‌سازد، پس منو هنگام باز شدن صفحه نمی‌پرد.
 * موبایل: منو از سمت راست روی صفحه می‌آید و با ✕، Esc یا ضربه بیرون از آن بسته می‌شود.
 */
(function () {
    const panel = document.querySelector('[data-panel]');
    const menu = document.getElementById('panel-menu');
    const toggle = document.querySelector('[data-panel-toggle]');
    if (!panel || !menu || !toggle) return;

    // همان مرزی که در charsoo.css برای چیدمان پنل آمده است
    const desktop = window.matchMedia('(min-width: 1024px)');

    function isOpen() {
        return desktop.matches
            ? panel.dataset.menu !== 'closed'
            : panel.classList.contains('is-open');
    }

    function describe() {
        const open = isOpen();
        const label = open ? 'بستن منوی پنل' : 'باز کردن منوی پنل';
        toggle.setAttribute('aria-expanded', String(open));
        toggle.setAttribute('aria-label', label);
        toggle.title = label;
    }

    function setDesktop(open) {
        if (open) delete panel.dataset.menu;
        else panel.dataset.menu = 'closed';

        document.cookie = 'cs_panel_menu=' + (open ? 'open' : 'closed')
            + '; path=/; max-age=31536000; samesite=lax'
            + (window.location.protocol === 'https:' ? '; secure' : '');
        describe();
    }

    function openMobile() {
        panel.classList.add('is-open');
        document.documentElement.classList.add('cs-lock');
        menu.setAttribute('role', 'dialog');
        menu.setAttribute('aria-modal', 'true');
        describe();

        const closeButton = menu.querySelector('[data-panel-close]');
        if (closeButton) closeButton.focus();
    }

    function closeMobile(returnFocus) {
        if (!panel.classList.contains('is-open')) return;

        panel.classList.remove('is-open');
        document.documentElement.classList.remove('cs-lock');
        menu.removeAttribute('role');
        menu.removeAttribute('aria-modal');
        describe();
        if (returnFocus) toggle.focus();
    }

    toggle.addEventListener('click', function () {
        if (desktop.matches) setDesktop(!isOpen());
        else if (isOpen()) closeMobile(true);
        else openMobile();
    });

    panel.addEventListener('click', function (event) {
        if (event.target.closest('[data-panel-close]')) closeMobile(true);
    });

    document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape') closeMobile(true);
    });

    // تا وقتی منو روی صفحه‌ی موبایل باز است، کلید Tab داخل همان می‌چرخد
    menu.addEventListener('keydown', function (event) {
        if (event.key !== 'Tab' || !panel.classList.contains('is-open')) return;

        const items = menu.querySelectorAll('a[href], button:not([disabled])');
        const first = items[0];
        const last = items[items.length - 1];

        if (event.shiftKey && document.activeElement === first) {
            event.preventDefault();
            last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
            event.preventDefault();
            first.focus();
        }
    });

    // با بزرگ شدن پنجره یا برگشتن با دکمه‌ی «بازگشت» مرورگر، منوی موبایل باز نماند
    desktop.addEventListener('change', function () {
        closeMobile(false);
        describe();
    });
    window.addEventListener('pageshow', function (event) {
        if (event.persisted) closeMobile(false);
    });

    describe();
})();
