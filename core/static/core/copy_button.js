/*
 * دکمه‌ی کپی: <button type="button" data-copy="متن">کپی</button>
 * روی http ساده (بدون HTTPS) مرورگر navigator.clipboard ندارد و از روش قدیمی استفاده می‌شود.
 */
(function () {
    function oldCopy(text) {
        const box = document.createElement('textarea');
        box.value = text;
        box.setAttribute('readonly', '');
        box.style.position = 'fixed';
        box.style.opacity = '0';
        document.body.appendChild(box);
        box.select();
        box.setSelectionRange(0, text.length);

        try {
            return document.execCommand('copy');
        } catch (problem) {
            return false;
        } finally {
            box.remove();
        }
    }

    async function copy(text) {
        if (navigator.clipboard && window.isSecureContext) {
            try {
                await navigator.clipboard.writeText(text);
                return true;
            } catch (problem) {
                // اجازه‌ی کلیپ‌بورد داده نشده؛ روش قدیمی امتحان می‌شود
            }
        }

        return oldCopy(text);
    }

    document.addEventListener('click', async function (event) {
        const button = event.target.closest('[data-copy]');
        if (!button) return;

        const label = button.dataset.label || button.textContent;
        button.dataset.label = label;

        const done = await copy(button.dataset.copy);
        button.textContent = done ? 'کپی شد ✓' : 'کپی نشد';

        clearTimeout(button.copyTimer);
        button.copyTimer = setTimeout(function () { button.textContent = label; }, 2000);
    });
})();
