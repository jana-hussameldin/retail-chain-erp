/* Retail Chain's 3-step employment application wizard (it was the paper
   form's seven). Plain JS, no framework: this page is served to the public, cold, without the
   backend's asset bundle. */
(function () {
    'use strict';

    var TOTAL_STEPS = 3;
    // A draft holds the national ID and the address, and the form is often filled on a shared
    // computer: it is kept a day at most, and removed once the application is sent.
    var DRAFT_PREFIX = 'rc_apply_draft_';
    var DRAFT_MAX_AGE_MS = 24 * 60 * 60 * 1000;

    // Relatives, training and references are filled by HR at the interview now.
    var TABLE_FIELDS = {
        experience: ['company_name', 'job_title', 'date_from', 'date_to', 'salary',
            'leave_reason'],
    };

    // An Arabic phone keyboard types ٠-٩ (or Persian ۰-۹); JS's \d is ASCII only, so the ID was
    // refused as typed. Said as the Western digits the server stores and searches.
    function westernDigits(value) {
        return (value || '').replace(/[٠-٩۰-۹]/g, function (c) {
            return String(c.charCodeAt(0) & 0xF);
        });
    }

    function init() {
        var form = document.getElementById('rc_apply_form');
        if (!form) { return; }

        var jobId = form.getAttribute('data-job-id');
        var draftKey = DRAFT_PREFIX + jobId;
        var step = 1;
        var tableCounters = { experience: 0 };
        var photoData = null;

        // ---------------------------------------------------------------- step navigation

        function showStep(n) {
            document.querySelectorAll('.rc-step').forEach(function (el) {
                var isTarget = parseInt(el.getAttribute('data-step'), 10) === n;
                el.classList.toggle('d-none', !isTarget);
                if (isTarget) {
                    el.classList.remove('rc-step-enter');
                    // Reflow so the class can be re-added and the transition replays.
                    void el.offsetWidth;
                    el.classList.add('rc-step-enter');
                }
            });
            document.querySelectorAll('.rc-stepper-item').forEach(function (item) {
                var at = parseInt(item.getAttribute('data-stepper'), 10);
                item.classList.toggle('rc-done', at < n);
                item.classList.toggle('rc-current', at === n);
                if (at === n) { item.setAttribute('aria-current', 'step'); }
                else { item.removeAttribute('aria-current'); }
            });
            document.getElementById('rc_btn_back').classList.toggle('invisible', n === 1);
            document.getElementById('rc_btn_next').classList.toggle('d-none', n === TOTAL_STEPS);
            document.getElementById('rc_btn_submit').classList.toggle('d-none', n !== TOTAL_STEPS);
            window.scrollTo({ top: form.offsetTop - 20, behavior: 'smooth' });
        }

        function fieldsInStep(n) {
            var section = form.querySelector('.rc-step[data-step="' + n + '"]');
            return section ? section.querySelectorAll('[data-field], [data-validate]') : [];
        }

        function setInvalid(el, message) {
            el.classList.add('is-invalid');
            var feedback = el.parentElement.querySelector('.invalid-feedback');
            if (feedback) { feedback.textContent = message; }
        }

        function clearInvalid(el) {
            el.classList.remove('is-invalid');
        }

        function validateField(el) {
            clearInvalid(el);
            var value = el.value.trim();
            if (el.hasAttribute('required') && !value) {
                setInvalid(el, 'هذا الحقل إجباري'); return false;
            }
            var kind = el.getAttribute('data-validate');
            if ((kind === 'national_id' || kind === 'mobile') && value !== westernDigits(value)) {
                value = westernDigits(value);
                el.value = value;
            }
            if (kind === 'national_id' && value && !/^\d{14}$/.test(value)) {
                setInvalid(el, 'رقم البطاقة يجب أن يكون 14 رقمًا'); return false;
            }
            if (kind === 'mobile' && value && !/^\d{11}$/.test(value)) {
                setInvalid(el, 'رقم الموبايل يجب أن يكون 11 رقمًا'); return false;
            }
            if (kind === 'email' && value && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value)) {
                setInvalid(el, 'صيغة البريد الإلكتروني غير صحيحة'); return false;
            }
            return true;
        }

        function validateStep(n) {
            var ok = true;
            fieldsInStep(n).forEach(function (el) {
                if (el.type === 'checkbox') { return; }
                if (!validateField(el)) { ok = false; }
            });
            if (n === TOTAL_STEPS) {
                var agree = document.getElementById('rc_declaration_agreed');
                if (!agree.checked) {
                    document.getElementById('rc_form_error').textContent =
                        'يجب الموافقة على الإقرار قبل الإرسال.';
                    document.getElementById('rc_form_error').classList.remove('d-none');
                    ok = false;
                }
            }
            return ok;
        }

        // On a phone the buttons are at the foot and the field at fault is screens above: without
        // this, a press that failed looked like a press that did nothing.
        function revealProblem() {
            var bad = form.querySelector('.rc-step:not(.d-none) .is-invalid');
            var target = bad || document.getElementById('rc_form_error');
            if (!target) { return; }
            target.scrollIntoView({ behavior: 'smooth', block: 'center' });
            if (bad) { bad.focus({ preventScroll: true }); }
        }

        document.getElementById('rc_btn_next').addEventListener('click', function () {
            if (!validateStep(step)) { revealProblem(); return; }
            step = Math.min(step + 1, TOTAL_STEPS);
            showStep(step);
            saveDraft();
        });
        document.getElementById('rc_btn_back').addEventListener('click', function () {
            step = Math.max(step - 1, 1);
            showStep(step);
        });

        // ---------------------------------------------------------------- conditional fields

        function toggle(el, shown) {
            el.classList.toggle('d-none', !shown);
        }

        var workedBefore = document.getElementById('rc_worked_before');
        workedBefore.addEventListener('change', function () {
            toggle(document.getElementById('rc_worked_before_wrap'), workedBefore.checked);
        });

        // ---------------------------------------------------------------- past jobs, as cards

        var EXPERIENCE_INPUTS = [
            ['company_name', 'text', 'اسم المكان', 'rc-exp-wide'],
            ['job_title', 'text', 'ماذا كنت تعمل', 'rc-exp-wide'],
            ['date_from', 'date', 'من', ''],
            ['date_to', 'date', 'حتى', ''],
            ['salary', 'text', 'الراتب', ''],
            ['leave_reason', 'text', 'سبب ترك العمل', ''],
        ];

        function addRow(tableName) {
            var list = document.getElementById('gh_' + tableName + '_list');
            var card = document.createElement('div');
            card.className = 'rc-exp-card';
            card.setAttribute('data-row-index', tableCounters[tableName]++);
            card.innerHTML = '<button type="button" class="rc-exp-remove" aria-label="احذف">'
                + '<i class="fa fa-times"></i></button><div class="rc-exp-grid">'
                + EXPERIENCE_INPUTS.map(function (input) {
                    return '<label class="' + input[3] + '"><span>' + input[2] + '</span>'
                        + '<input type="' + input[1] + '" class="form-control" data-row-field="'
                        + input[0] + '"/></label>';
                }).join('') + '</div>';
            list.appendChild(card);
            card.querySelector('.rc-exp-remove').addEventListener('click', function () {
                card.remove();
                saveDraft();
            });
            return card;
        }

        document.querySelectorAll('[data-add-row]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var card = addRow(btn.getAttribute('data-add-row'));
                card.querySelector('input').focus();
            });
        });
        // The list starts with one card already, to show what is asked.
        Object.keys(TABLE_FIELDS).forEach(addRow);

        function collectTable(tableName) {
            var list = document.getElementById('gh_' + tableName + '_list');
            var rows = [];
            list.querySelectorAll('.rc-exp-card').forEach(function (card) {
                var row = {};
                card.querySelectorAll('[data-row-field]').forEach(function (input) {
                    row[input.getAttribute('data-row-field')] = input.value;
                });
                rows.push(row);
            });
            return rows;
        }

        // ---------------------------------------------------------------- photo

        var photoInput = document.getElementById('rc_photo_input');
        photoInput.addEventListener('change', function () {
            var file = photoInput.files[0];
            if (!file) { return; }
            var reader = new FileReader();
            reader.onload = function () {
                photoData = reader.result;
                document.getElementById('rc_photo_preview').innerHTML =
                    '<img src="' + photoData + '" class="rc-photo-img"/>';
            };
            reader.readAsDataURL(file);
        });

        // The signature pad was removed: the declaration is the consent box and the name typed
        // under it.

        // ---------------------------------------------------------------- draft persistence

        function collectFlatFields() {
            var data = {};
            form.querySelectorAll('[data-field]').forEach(function (el) {
                if (el.type === 'checkbox') { data[el.getAttribute('data-field')] = el.checked; }
                else if (el.type !== 'file') { data[el.getAttribute('data-field')] = el.value; }
            });
            return data;
        }

        function saveDraft() {
            try {
                var draft = collectFlatFields();
                Object.keys(TABLE_FIELDS).forEach(function (name) {
                    draft['__table_' + name] = collectTable(name);
                });
                draft.__saved_at = Date.now();
                localStorage.setItem(draftKey, JSON.stringify(draft));
            } catch (e) { /* private mode or full storage: the form still works without it */ }
        }

        // The draft stored under `raw`, or null when it is unreadable or older than a day.
        function freshDraft(raw) {
            var draft;
            try { draft = JSON.parse(raw); } catch (e) { return null; }
            if (!draft || typeof draft.__saved_at !== 'number'
                    || Date.now() - draft.__saved_at > DRAFT_MAX_AGE_MS) {
                return null;
            }
            return draft;
        }

        // Every job's stale draft, not only this one's: whoever sits here next opens another job.
        function dropStaleDrafts() {
            try {
                for (var i = localStorage.length - 1; i >= 0; i--) {
                    var key = localStorage.key(i);
                    if (key && key.indexOf(DRAFT_PREFIX) === 0
                            && !freshDraft(localStorage.getItem(key))) {
                        localStorage.removeItem(key);
                    }
                }
            } catch (e) { /* no storage: nothing was kept */ }
        }

        function restoreDraft() {
            var raw;
            try { raw = localStorage.getItem(draftKey); } catch (e) { return; }
            if (!raw) { return; }
            var draft = freshDraft(raw);
            if (!draft) { return; }
            form.querySelectorAll('[data-field]').forEach(function (el) {
                var key = el.getAttribute('data-field');
                // A hidden field is the page's to set (the job's one branch), not the draft's.
                if (!(key in draft) || el.type === 'hidden') { return; }
                if (el.type === 'checkbox') {
                    el.checked = !!draft[key];
                    el.dispatchEvent(new Event('change'));
                } else {
                    el.value = draft[key];
                }
            });
        }

        // The date of birth an Egyptian national ID carries: century (2 or 3), then YYMMDD.
        var nationalId = form.querySelector('[data-field="id_card_number"]');
        var birthDate = document.getElementById('rc_birth_date');
        var birthDateHint = document.getElementById('rc_birth_date_hint');
        function birthFromNationalId(value) {
            var m = /^([23])(\d{2})(\d{2})(\d{2})\d{7}$/.exec((value || '').trim());
            if (!m) { return null; }
            var year = (m[1] === '2' ? 1900 : 2000) + parseInt(m[2], 10);
            var month = parseInt(m[3], 10), day = parseInt(m[4], 10);
            var born = new Date(Date.UTC(year, month - 1, day));
            if (born.getUTCMonth() !== month - 1 || born.getUTCDate() !== day || born > new Date()) {
                return null;
            }
            return year + '-' + m[3] + '-' + m[4];
        }
        // The governorate of birth is the ID's 8th and 9th digits: said back under the number with
        // the date, and offered as the governorate while none is chosen.
        var governorate = document.getElementById('rc_governorate');
        var birthPlace = document.getElementById('rc_birth_place');
        var idHint = document.getElementById('rc_id_hint');
        var idHintText = document.getElementById('rc_id_hint_text');
        function birthGovernorate(value) {
            var code = (value || '').trim().slice(7, 9);
            if (code === '88') { return { name: 'خارج مصر', option: null }; }
            var option = governorate && governorate.querySelector('option[data-code="' + code + '"]');
            return option ? { name: option.value, option: option } : null;
        }
        function fillBirthDate() {
            if (!nationalId || !birthDate) { return; }
            var typed = westernDigits(nationalId.value);
            if (typed !== nationalId.value) { nationalId.value = typed; }
            var born = birthFromNationalId(nationalId.value);
            if (born) { birthDate.value = born; }
            birthDate.readOnly = !!born;
            if (birthDateHint) { birthDateHint.classList.toggle('d-none', !born); }
            var place = born ? birthGovernorate(nationalId.value) : null;
            if (birthPlace) { birthPlace.value = place ? place.name : ''; }
            if (place && place.option && governorate && !governorate.value) {
                governorate.value = place.option.value;
            }
            if (idHint) {
                var parts = born ? born.split('-') : [];
                idHintText.textContent = born ? 'تاريخ الميلاد ' + parts[2] + '/' + parts[1] + '/'
                    + parts[0] + (place ? ' · مولود في ' + place.name : '')
                    + ' — عُرفوا من الرقم القومي' : '';
                idHint.classList.toggle('d-none', !born);
            }
        }
        if (nationalId) { nationalId.addEventListener('input', fillBirthDate); }

        var branchSelect = form.querySelector('select[data-field="opening_branch_id"]');
        var branchAddress = document.getElementById('rc_branch_address');
        function showBranchAddress() {
            if (!branchSelect || !branchAddress) { return; }
            var option = branchSelect.options[branchSelect.selectedIndex];
            var address = option ? option.getAttribute('data-address') : '';
            branchAddress.textContent = address || '';
            branchAddress.classList.toggle('d-none', !address);
        }
        if (branchSelect) { branchSelect.addEventListener('change', showBranchAddress); }

        form.addEventListener('input', function () { saveDraft(); });
        form.addEventListener('change', function () { saveDraft(); });
        dropStaleDrafts();
        restoreDraft();
        showBranchAddress();
        fillBirthDate();

        // ---------------------------------------------------------------- submission

        document.getElementById('rc_btn_submit').addEventListener('click', function () {
            if (!validateStep(TOTAL_STEPS)) { revealProblem(); return; }
            var submitBtn = document.getElementById('rc_btn_submit');
            submitBtn.disabled = true;
            submitBtn.textContent = 'جارٍ الإرسال...';

            var payload = collectFlatFields();
            payload.photo = photoData;
            Object.keys(TABLE_FIELDS).forEach(function (name) {
                payload[name] = collectTable(name);
            });

            fetch('/jobs/apply/submit/' + jobId, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            }).then(function (resp) { return resp.json(); }).then(function (result) {
                if (result.error) {
                    var msg = result.message || 'توجد مشكلة في البيانات المدخلة، راجعها من فضلك.';
                    document.getElementById('rc_form_error').textContent = msg;
                    document.getElementById('rc_form_error').classList.remove('d-none');
                    submitBtn.disabled = false;
                    submitBtn.textContent = 'إرسال الطلب';
                    revealProblem();
                    return;
                }
                try { localStorage.removeItem(draftKey); } catch (e) { /* ignore */ }
                window.location.href = '/jobs/apply/thank-you/' + result.id + '?token='
                    + encodeURIComponent(result.token);
            }).catch(function () {
                document.getElementById('rc_form_error').textContent =
                    'حدث خطأ في الاتصال، حاول مرة أخرى.';
                document.getElementById('rc_form_error').classList.remove('d-none');
                submitBtn.disabled = false;
                submitBtn.textContent = 'إرسال الطلب';
                revealProblem();
            });
        });

        showStep(step);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
