/**
 * Proofing Gallery upload page: drop zone preview, live summary in the action
 * bar, and add/remove rows for the PhotoLabel formset. Uploading itself is
 * chunked-gallery-upload.js; without JS the plain form still submits.
 */
(function () {
    'use strict';

    const form = document.getElementById('chunked-gallery-upload-form');
    if (!form) return;

    const text = form.dataset;
    const fileInput = form.querySelector('input[type="file"]');
    const reservation = form.querySelector('[name="reservation"]');
    const drop = form.querySelector('[data-dropzone]');
    const STRIP_MAX = 8;
    let stripUrls = [];

    function formatSize(bytes) {
        if (bytes >= 1024 * 1024 * 1024) return (bytes / 1024 / 1024 / 1024).toFixed(1) + ' GB';
        if (bytes >= 1024 * 1024) return Math.round(bytes / 1024 / 1024) + ' MB';
        return Math.max(1, Math.round(bytes / 1024)) + ' KB';
    }

    function photosLine(files) {
        if (!files.length) return text.textNoPhotos;
        const size = formatSize(files.reduce((sum, f) => sum + f.size, 0));
        const template = files.length === 1 ? text.textOnePhoto : text.textManyPhotos;
        return template.replace('{count}', files.length).replace('{size}', size);
    }

    // Option text is "specialist — date time — service — client" (forms.py).
    function clientName() {
        const option = reservation && reservation.selectedOptions[0];
        if (!option || !option.value) return '';
        const parts = option.textContent.split(' — ');
        return parts[parts.length - 1].trim();
    }

    // ---------- drop zone ----------
    function renderDrop() {
        const files = Array.from(fileInput.files || []);
        const empty = drop.querySelector('.pgu-drop-empty');
        const filled = drop.querySelector('.pgu-drop-filled');
        const strip = drop.querySelector('[data-strip]');
        stripUrls.forEach((url) => URL.revokeObjectURL(url));
        stripUrls = [];
        strip.textContent = '';
        empty.hidden = files.length > 0;
        filled.hidden = files.length === 0;
        drop.classList.toggle('has-files', files.length > 0);
        files.slice(0, STRIP_MAX).forEach((file) => {
            const url = URL.createObjectURL(file);
            stripUrls.push(url);
            const img = document.createElement('img');
            img.src = url;
            img.alt = '';
            img.decoding = 'async';
            strip.appendChild(img);
        });
        if (files.length > STRIP_MAX) {
            const more = document.createElement('span');
            more.className = 'pgu-drop-more';
            more.textContent = '+' + (files.length - STRIP_MAX);
            strip.appendChild(more);
        }
        drop.querySelector('[data-count]').textContent = photosLine(files);
    }

    ['dragenter', 'dragover'].forEach((type) => drop.addEventListener(type, () => drop.classList.add('is-dragging')));
    ['dragleave', 'drop'].forEach((type) => drop.addEventListener(type, () => drop.classList.remove('is-dragging')));

    // ---------- labels formset ----------
    const rows = form.querySelector('[data-label-rows]');
    const template = document.getElementById('label-row-template');
    const addBtn = form.querySelector('[data-add-label]');
    const total = form.querySelector('[name="labels-TOTAL_FORMS"]');

    // Django reads forms 0..TOTAL_FORMS-1, so names must stay contiguous.
    function reindex() {
        rows.querySelectorAll('.label-formset-row').forEach((row, index) => {
            row.querySelectorAll('[name], [id], [for]').forEach((el) => {
                ['name', 'id', 'for'].forEach((attr) => {
                    const value = el.getAttribute(attr);
                    if (value) el.setAttribute(attr, value.replace(/labels-(\d+|__prefix__)-/, 'labels-' + index + '-'));
                });
            });
        });
        total.value = rows.querySelectorAll('.label-formset-row').length;
    }

    addBtn.hidden = false;
    addBtn.addEventListener('click', () => {
        rows.appendChild(template.content.cloneNode(true));
        reindex();
        const inputs = rows.querySelectorAll('input[type="text"]');
        inputs[inputs.length - 1].focus();
        renderSummary();
    });
    rows.addEventListener('click', (event) => {
        const btn = event.target.closest('[data-remove-label]');
        if (!btn) return;
        const row = btn.closest('.label-formset-row');
        if (rows.querySelectorAll('.label-formset-row').length === 1) {
            row.querySelector('input').value = '';
            row.querySelector('input').focus();
        } else {
            row.remove();
            reindex();
            addBtn.focus();
        }
        renderSummary();
    });
    rows.addEventListener('keydown', (event) => {
        // Enter in a label adds the next one instead of submitting the upload.
        if (event.key === 'Enter' && event.target.matches('input[type="text"]')) {
            event.preventDefault();
            if (event.target.value.trim()) addBtn.click();
        }
    });
    rows.addEventListener('input', () => renderSummary());

    // ---------- action bar summary ----------
    function renderSummary() {
        const name = clientName();
        form.querySelector('[data-summary-client]').textContent = name || text.textNoClient;
        const labels = Array.from(rows.querySelectorAll('input[type="text"]'))
            .map((input) => input.value.trim()).filter(Boolean);
        let line = photosLine(Array.from(fileInput.files || []));
        if (labels.length) line += '. ' + text.textLabels.replace('{labels}', labels.join(', '));
        form.querySelector('[data-summary-photos]').textContent = line;
    }

    fileInput.addEventListener('change', () => { renderDrop(); renderSummary(); });
    if (reservation) reservation.addEventListener('change', renderSummary);
    renderDrop();
    renderSummary();
})();
