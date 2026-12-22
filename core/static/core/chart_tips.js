/*
 * راهنمای شناور نمودارهای پنل مدیریت.
 * نمودار را سرور می‌سازد و بدون این فایل هم کامل دیده می‌شود؛ این‌جا فقط با ماوس، لمس یا
 * کلیدهای جهت، عددهای همان ستون یا ردیف کنارش نشان داده می‌شود (متن در <template> هر کدام است).
 */
(function () {
    document.querySelectorAll('[data-chart]').forEach(function (chart) {
        const marks = Array.from(chart.querySelectorAll('[data-mark]'));
        const tip = chart.querySelector('[data-tip]');
        const columns = chart.dataset.chart === 'columns';
        let current = null;

        if (!marks.length || !tip) return;

        function place(mark) {
            const area = chart.getBoundingClientRect();
            const box = mark.getBoundingClientRect();
            const room = chart.clientWidth - tip.offsetWidth;
            let left;

            if (columns) {
                // کنار ستون، سمتی که جا بیشتر است
                const start = box.left - area.left;
                left = start + box.width / 2 < chart.clientWidth / 2
                    ? start + box.width + 6
                    : start - tip.offsetWidth - 6;
                tip.style.top = '0px';
            } else {
                left = room / 2;
                tip.style.top = (box.bottom - area.top + 4) + 'px';
            }

            tip.style.left = Math.max(0, Math.min(left, room)) + 'px';
        }

        function show(mark) {
            if (mark === current) return;
            if (current) current.classList.remove('is-active');

            current = mark;
            mark.classList.add('is-active');
            tip.replaceChildren(mark.querySelector('template').content.cloneNode(true));
            tip.hidden = false;
            place(mark);
        }

        function hide() {
            if (current) current.classList.remove('is-active');
            current = null;
            tip.hidden = true;
        }

        // در لمس، event.target همان ستونی می‌ماند که انگشت اول روی آن نشسته؛ با مختصات،
        // کشیدن انگشت روی نمودار هم ستون به ستون جلو می‌رود.
        function follow(event) {
            const under = document.elementFromPoint(event.clientX, event.clientY);
            const mark = under && under.closest('[data-mark]');
            if (mark && chart.contains(mark)) show(mark);
        }

        chart.addEventListener('pointermove', follow);
        chart.addEventListener('pointerdown', follow);
        chart.addEventListener('focusout', hide);

        // با برداشتن انگشت هم pointerleave می‌آید؛ در لمس، عددها تا ضربه‌ی بعدی یا اسکرول می‌مانند
        chart.addEventListener('pointerleave', function (event) {
            if (event.pointerType !== 'touch') hide();
        });
        chart.addEventListener('pointercancel', hide);
        document.addEventListener('pointerdown', function (event) {
            if (!chart.contains(event.target)) hide();
        });

        if (!columns) {
            chart.addEventListener('focusin', function (event) {
                const mark = event.target.closest('[data-mark]');
                if (mark) show(mark);
            });
            return;
        }

        chart.addEventListener('keydown', function (event) {
            const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];

            if (event.key === 'Escape') hide();
            if (!step) return;

            event.preventDefault();
            const from = current ? marks.indexOf(current) : (step > 0 ? -1 : marks.length);
            show(marks[Math.max(0, Math.min(from + step, marks.length - 1))]);
        });
    });
})();
