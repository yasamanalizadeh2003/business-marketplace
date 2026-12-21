/*
 * فرستادن فرم بدون بارگذاری دوباره‌ی صفحه (برای فرم‌های دارای data-ajax-form).
 * در صورت خطا، پیام هر فیلد زیر خودش (data-error-for) و فهرست همه‌ی خطاها بالای فرم
 * (data-form-errors) نشان داده می‌شود و فایل‌های انتخاب‌شده سر جایشان می‌مانند.
 */
(function () {
    function fieldLabel(form, name) {
        const input = form.querySelector('[name="' + name + '"]');
        const label = input && input.id ? form.querySelector('label[for="' + input.id + '"]') : null;
        return label ? label.textContent.replace(/\s+/g, ' ').trim() : '';
    }

    function showErrors(form, data) {
        form.querySelectorAll('[data-error-for]').forEach(function (box) { box.innerHTML = ''; });
        const summary = form.querySelector('[data-form-errors]');
        const lines = [];

        (data.non_field_errors || []).forEach(function (message) { lines.push(message); });

        Object.keys(data.errors || {}).forEach(function (name) {
            const messages = data.errors[name];
            const box = form.querySelector('[data-error-for="' + name + '"]');
            const label = fieldLabel(form, name);

            messages.forEach(function (message) {
                lines.push(label ? label + ': ' + message : message);
                if (box) {
                    const p = document.createElement('p');
                    p.className = 'cs-field-error';
                    p.textContent = message;
                    box.appendChild(p);
                }
            });
        });

        if (summary) {
            summary.innerHTML = '';
            if (lines.length) {
                const title = document.createElement('p');
                title.className = 'cs-form-errors-title';
                title.textContent = 'لطفاً این موارد را درست کنید:';
                const list = document.createElement('ul');
                lines.forEach(function (line) {
                    const li = document.createElement('li');
                    li.textContent = line;
                    list.appendChild(li);
                });
                summary.appendChild(title);
                summary.appendChild(list);
                summary.hidden = false;
                summary.scrollIntoView({ behavior: 'smooth', block: 'center' });
            } else {
                summary.hidden = true;
            }
        }
    }

    document.addEventListener('submit', async function (event) {
        const form = event.target.closest('form[data-ajax-form]');
        if (!form || !window.fetch || !window.FormData) return;

        event.preventDefault();
        const button = form.querySelector('[type="submit"]');
        const buttonText = button ? button.textContent : '';

        if (button) {
            button.disabled = true;
            button.textContent = 'در حال ارسال…';
        }

        try {
            const response = await fetch(form.getAttribute('action') || window.location.href, {
                method: 'POST',
                body: new FormData(form),
                credentials: 'same-origin',
                headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' },
            });
            const data = await response.json();

            if (data.ok && data.redirect) {
                window.location.assign(data.redirect);
                return;
            }

            showErrors(form, data);
        } catch (problem) {
            // اگر پاسخ JSON نبود (مثلاً خطای سرور)، فرستادن عادی انجام شود.
            form.removeAttribute('data-ajax-form');
            form.submit();
            return;
        }

        if (button) {
            button.disabled = false;
            button.textContent = buttonText;
        }
    });
})();
