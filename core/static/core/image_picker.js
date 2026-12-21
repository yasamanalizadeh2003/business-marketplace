/*
 * انتخاب چند عکس با پیش‌نمایش (برای input[type=file][data-image-picker]).
 * هر بار انتخاب، عکس‌های قبلی را نگه می‌دارد (رفتار پیش‌فرض مرورگر جایگزین کردن است)،
 * سقف تعداد و حجم را همان‌جا بررسی می‌کند و برای هر عکس دکمه‌ی حذف دارد.
 */
(function () {
    function setup(input) {
        const max = Number(input.dataset.max) || 1;
        const maxBytes = (Number(input.dataset.maxMb) || 5) * 1024 * 1024;
        // دکمه‌ی فارسی به‌جای «Choose File» مرورگر؛ خود فیلد پنهان اما در دسترس می‌ماند.
        if (input.id) {
            const button = document.createElement('label');
            button.htmlFor = input.id;
            button.className = 'cs-picker-button';
            button.innerHTML = '<span aria-hidden="true">📷</span> ' + (max > 1 ? 'افزودن عکس' : 'انتخاب عکس');
            input.classList.add('cs-picker-input');
            input.insertAdjacentElement('beforebegin', button);
            input.addEventListener('focus', function () { button.classList.add('is-focus'); });
            input.addEventListener('blur', function () { button.classList.remove('is-focus'); });
        }

        const previews = document.createElement('div');
        previews.className = 'cs-picker-previews';
        const note = document.createElement('p');
        note.className = 'cs-picker-note';
        input.insertAdjacentElement('afterend', previews);
        previews.insertAdjacentElement('afterend', note);

        let files = Array.from(input.files || []);

        function sync() {
            if (window.DataTransfer) {
                const transfer = new DataTransfer();
                files.forEach(function (file) { transfer.items.add(file); });
                input.files = transfer.files;
            }

            previews.innerHTML = '';
            files.forEach(function (file, index) {
                const item = document.createElement('div');
                item.className = 'cs-picker-item';
                const img = document.createElement('img');
                img.alt = file.name;
                img.src = URL.createObjectURL(file);
                const remove = document.createElement('button');
                remove.type = 'button';
                remove.className = 'cs-picker-remove';
                remove.setAttribute('aria-label', 'حذف این عکس');
                remove.textContent = '✕';
                remove.addEventListener('click', function () {
                    files.splice(index, 1);
                    note.textContent = '';
                    sync();
                });
                item.appendChild(img);
                item.appendChild(remove);
                previews.appendChild(item);
            });

            input.classList.toggle('cs-picker-full', files.length >= max && max > 1);
            const pickerButton = input.previousElementSibling;
            if (pickerButton && pickerButton.classList.contains('cs-picker-button')) {
                pickerButton.classList.toggle('is-full', files.length >= max && max > 1);
                if (max === 1) {
                    pickerButton.lastChild.textContent = files.length ? ' تغییر عکس' : ' انتخاب عکس';
                }
            }
            const counter = input.dataset.counter && document.getElementById(input.dataset.counter);
            if (counter) counter.textContent = files.length + ' از ' + max + ' عکس انتخاب شده';
        }

        input.addEventListener('change', function () {
            const chosen = Array.from(input.files || []);
            const messages = [];

            // برای فیلد تک‌عکسی، عکس تازه جای قبلی را می‌گیرد.
            if (max === 1 && chosen.length) files = [];

            chosen.forEach(function (file) {
                const duplicate = files.some(function (f) { return f.name === file.name && f.size === file.size; });
                if (duplicate) return;
                if (!file.type.startsWith('image/')) {
                    messages.push('«' + file.name + '» عکس نیست.');
                } else if (file.size > maxBytes) {
                    messages.push('حجم «' + file.name + '» بیشتر از ' + (maxBytes / 1048576) + ' مگابایت است.');
                } else if (files.length >= max) {
                    messages.push('حداکثر ' + max + ' عکس می‌توانید انتخاب کنید.');
                } else {
                    files.push(file);
                }
            });

            note.textContent = messages.join(' ');
            sync();
        });

        sync();
    }

    document.addEventListener('DOMContentLoaded', function () {
        document.querySelectorAll('input[type="file"][data-image-picker]').forEach(setup);
    });
})();
