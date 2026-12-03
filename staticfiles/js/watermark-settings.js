/**
 * Watermark Settings step on the proofing upload page: preset cards, the
 * manual controls, and a live preview drawn in the browser on the first photo
 * the photographer selected (a sample scene until then). Nothing is sent to
 * the server here; chunked-gallery-upload.js posts the controls on `create`.
 *
 * The preview mirrors the server's Pillow renderer (main_app/proof_derivative.py,
 * whose docstring lists the geometry): same DejaVu Sans file (served as a web
 * font), font size from the shorter side / 40, brick tiling on a square around
 * the photo's centre, rotated 30° clockwise. Presets and factors come from
 * main_app/watermark.py via json_script.
 */
(function () {
    'use strict';

    const root = document.querySelector('[data-wmk]');
    const dataEl = document.getElementById('watermark-data');
    if (!root || !dataEl) return;

    const DATA = JSON.parse(dataEl.textContent);
    const form = root.closest('form');
    const select = form.querySelector('[name="reservation"]');
    const fileInput = form.querySelector('input[type="file"]');
    const text = root.dataset;

    const FONT_FAMILY = '"Watermark DejaVu Sans", sans-serif';
    const ROTATION = 30 * Math.PI / 180;  // Pillow's rotate(-30) turns clockwise
    const SAMPLE_SIZE = [3000, 2000];
    const SAMPLE_RESERVATION = '19';
    const FIELDS = {
        placement: 'watermark_placement', density: 'watermark_density',
        text_size: 'watermark_text_size', opacity: 'watermark_opacity',
        max_size: 'watermark_max_size', extra_text: 'watermark_extra_text',
    };

    let photo = null;
    let photoUrl = null;
    let showingDraft = Boolean(DATA.drafts[select && select.value]);
    // The photographer's own choice, restored when they leave a draft's session.
    let ownSettings = showingDraft ? DATA.defaults : null;

    // ---------- reading and writing the controls ----------
    function control(name) {
        return root.querySelector('[name="' + name + '"]:checked')
            || root.querySelector('[name="' + name + '"]:not([type="radio"])');
    }

    function readSettings() {
        const settings = {};
        Object.values(FIELDS).forEach((name) => {
            const el = control(name);
            settings[name] = el ? el.value : '';
        });
        return settings;
    }

    function writeSettings(settings) {
        Object.keys(settings).forEach((name) => {
            const value = String(settings[name]);
            root.querySelectorAll('[name="' + name + '"]').forEach((el) => {
                if (el.type === 'radio') el.checked = el.value === value;
                else el.value = value;
            });
        });
    }

    function look(settings) {
        return {
            placement: settings[FIELDS.placement],
            density: settings[FIELDS.density],
            text_size: settings[FIELDS.text_size],
            opacity: Number(settings[FIELDS.opacity]),
            max_size: Number(settings[FIELDS.max_size]),
            extra_text: String(settings[FIELDS.extra_text] || '').trim(),
        };
    }

    function matchingPreset(s) {
        return Object.keys(DATA.presets).find((key) => {
            const p = DATA.presets[key];
            return p.placement === s.placement && p.density === s.density
                && p.text_size === s.text_size && p.opacity === s.opacity;
        });
    }

    function applyPreset(key) {
        const p = DATA.presets[key];
        const settings = {};
        settings[FIELDS.placement] = p.placement;
        settings[FIELDS.density] = p.density;
        settings[FIELDS.text_size] = p.text_size;
        settings[FIELDS.opacity] = p.opacity;
        writeSettings(settings);
    }

    function setLocked(locked) {
        root.toggleAttribute('data-locked', locked);
        root.querySelector('[data-locked-note]').hidden = !locked;
        root.querySelectorAll('input').forEach((el) => { el.disabled = locked; });
    }

    // ---------- the client's identity ----------
    function identity() {
        const id = select && select.value;
        const name = id && DATA.clients[id];
        if (!name) return { name: text.sampleName, line: text.sampleName + ' · #' + SAMPLE_RESERVATION };
        return { name: name, line: name + ' · #' + id };
    }

    // ---------- drawing ----------
    function sourceSize(maxSize) {
        const w = photo ? photo.naturalWidth : SAMPLE_SIZE[0];
        const h = photo ? photo.naturalHeight : SAMPLE_SIZE[1];
        const k = Math.min(1, maxSize / Math.max(w, h));
        return [Math.max(1, Math.round(w * k)), Math.max(1, Math.round(h * k))];
    }

    function drawScene(g, w, h) {
        if (photo) {
            g.drawImage(photo, 0, 0, w, h);
            return;
        }
        const sky = g.createLinearGradient(0, 0, 0, h);
        sky.addColorStop(0, '#c9d6df');
        sky.addColorStop(0.6, '#e9e4da');
        sky.addColorStop(1, '#8a8f7a');
        g.fillStyle = sky;
        g.fillRect(0, 0, w, h);
        [['#6f7a66', 0.66], ['#4f5a4a', 0.78], ['#343d33', 0.9]].forEach(([colour, y], i) => {
            g.fillStyle = colour;
            g.beginPath();
            g.moveTo(0, h);
            for (let x = 0; x <= w; x += w / 24) {
                g.lineTo(x, h * y + Math.sin((x / w) * 5 + i * 2) * h * 0.045);
            }
            g.lineTo(w, h);
            g.fill();
        });
        g.fillStyle = '#2a2a2a';
        g.beginPath();
        g.ellipse(w * 0.36, h * 0.74, w * 0.03, h * 0.14, 0, 0, Math.PI * 2);
        g.fill();
        g.beginPath();
        g.arc(w * 0.36, h * 0.56, h * 0.045, 0, Math.PI * 2);
        g.fill();
    }

    // Lays out every repeat in the server's coordinates (pixels of the photo
    // as the client receives it) and calls put(x, y, fontSize, align), where
    // y is the text's vertical middle, like Pillow's "lm"/"mm"/"rm" anchors.
    function layout(g, s, line, W, H, put) {
        const base = Math.max(Math.floor(Math.min(W, H) / 40), 14) * DATA.textSizeScale[s.text_size];
        const size = (factor) => Math.max(1, Math.round(base * factor));
        if (s.placement === 'tiled') {
            const fs = size(1);
            const [gapX, gapY] = DATA.densitySpacing[s.density];
            g.font = fs + 'px ' + FONT_FAMILY;
            const stepX = g.measureText(line).width + fs * gapX;
            const stepY = fs * gapY;
            // A square of side 2R centred on the photo, rotated about its centre.
            const R = Math.ceil(Math.hypot(W, H) / 2);
            g.translate(Math.floor(W / 2), Math.floor(H / 2));
            g.rotate(ROTATION);
            g.translate(-R, -R);
            const rows = Math.ceil((2 * R) / stepY) + 1;
            for (let row = 0; row < rows; row += 1) {
                for (let x = row % 2 ? -stepX / 2 : 0; x < 2 * R; x += stepX) {
                    put(x, row * stepY, fs, 'left');
                }
            }
        } else if (s.placement === 'center') {
            const fs = size(DATA.centerScale);
            const R = Math.ceil(Math.hypot(W, H) / 2);
            g.translate(Math.floor(W / 2), Math.floor(H / 2));
            g.rotate(ROTATION);
            g.translate(-R, -R);
            put(R, R, fs, 'center');
        } else {
            const fs = size(DATA.cornerScale);
            put(W - fs, H - fs, fs, 'right');
        }
    }

    function render(canvas, s, outWidth) {
        const [W, H] = sourceSize(s.max_size);
        const scale = outWidth / W;
        const w = Math.round(W * scale);
        const h = Math.round(H * scale);
        canvas.width = w;
        canvas.height = h;
        const g = canvas.getContext('2d');
        drawScene(g, w, h);

        const id = identity();
        const line = s.extra_text ? id.line + ' · ' + s.extra_text : id.line;
        const alpha = s.opacity / 100;
        // Pillow writes the fill over the outline (no blending between them),
        // then composites the layer once: draw the outline ring and the fill
        // as two opaque layers and blend each at its own alpha.
        const ring = document.createElement('canvas');
        const fill = document.createElement('canvas');
        [ring, fill].forEach((layer) => { layer.width = w; layer.height = h; });
        const rg = ring.getContext('2d');
        const fg = fill.getContext('2d');
        rg.lineJoin = 'round';
        rg.fillStyle = '#000';
        rg.strokeStyle = '#000';
        fg.fillStyle = '#fff';

        // Draw in the server's pixel coordinates, scaled down to the canvas.
        fg.scale(scale, scale);
        const puts = [];
        layout(fg, s, line, W, H, (x, y, fs, align) => puts.push([x, y, fs, align]));
        rg.setTransform(fg.getTransform());
        puts.forEach(([x, y, fs, align]) => {
            const font = fs + 'px ' + FONT_FAMILY;
            [rg, fg].forEach((ctx) => { ctx.font = font; ctx.textAlign = align; });
            // Pillow's middle anchor: halfway between ascender and descender
            // (DejaVu Sans: 0.928 and 0.236 of the size, if the browser
            // cannot say).
            const m = fg.measureText(line);
            const ascent = m.fontBoundingBoxAscent || fs * 0.928;
            const descent = m.fontBoundingBoxDescent || fs * 0.236;
            const baseline = y + (ascent - descent) / 2;
            rg.lineWidth = Math.max(Math.floor(fs / 14), 1) * 2;
            rg.strokeText(line, x, baseline);
            rg.fillText(line, x, baseline);
            fg.fillText(line, x, baseline);
        });
        // Cut the fill out of the outline so only the ring remains.
        rg.resetTransform();
        rg.globalCompositeOperation = 'destination-out';
        rg.drawImage(fill, 0, 0);

        g.globalAlpha = alpha * 80 / 110;
        g.drawImage(ring, 0, 0);
        g.globalAlpha = alpha;
        g.drawImage(fill, 0, 0);
        g.globalAlpha = 1;
    }

    function paint() {
        const s = look(readSettings());
        root.querySelectorAll('canvas[data-preview]').forEach((canvas) => {
            const key = canvas.dataset.preview;
            const preset = DATA.presets[key];
            const settings = preset ? Object.assign({}, s, preset) : s;
            render(canvas, settings, key === 'main' ? 1100 : 320);
        });

        const preset = matchingPreset(s);
        root.querySelectorAll('[name="wmk_preset"]').forEach((radio) => {
            radio.checked = radio.value === preset;
        });
        const density = root.querySelector('[data-density]');
        density.disabled = root.hasAttribute('data-locked') || s.placement !== 'tiled';
        root.querySelector('[data-corner-warn]').hidden = s.placement !== 'corner';
        root.querySelector('[data-opacity-out]').textContent = s.opacity + '%';

        const [W, H] = sourceSize(s.max_size);
        const caption = root.querySelector('[data-caption]');
        caption.textContent = text.textCaption.replace('{name}', identity().name);
        const small = document.createElement('small');
        small.textContent = (photo ? text.textSize : text.textSample)
            .replace('{width}', W).replace('{height}', H);
        caption.appendChild(small);
    }

    // ---------- events ----------
    root.addEventListener('input', (event) => {
        if (event.target.name === 'wmk_preset') applyPreset(event.target.value);
        paint();
    });

    // A session with a draft shows that draft's settings (read-only once it
    // has photos); leaving it brings back what the photographer had chosen.
    function onSessionChange() {
        const draft = DATA.drafts[select.value];
        if (!showingDraft) ownSettings = readSettings();
        if (draft) {
            setLocked(false);
            writeSettings(draft.settings);
            setLocked(draft.locked);
        } else {
            setLocked(false);
            if (showingDraft && ownSettings) writeSettings(ownSettings);
        }
        showingDraft = Boolean(draft);
        paint();
    }

    function usePhoto() {
        const file = fileInput.files && fileInput.files[0];
        if (photoUrl) URL.revokeObjectURL(photoUrl);
        photoUrl = null;
        photo = null;
        if (!file) {
            paint();
            return;
        }
        photoUrl = URL.createObjectURL(file);
        const img = new Image();
        img.onload = () => { photo = img; paint(); };
        img.onerror = () => paint();  // a format the browser cannot show: keep the sample
        img.src = photoUrl;
    }

    function start() {
        if (select) select.addEventListener('change', onSessionChange);
        if (fileInput) fileInput.addEventListener('change', usePhoto);
        paint();
    }

    // Draw only once the watermark font is in, or the first preview would use
    // a fallback font with different widths.
    const fontReady = document.fonts
        ? document.fonts.load('16px ' + FONT_FAMILY).catch(() => null)
        : Promise.resolve();
    fontReady.then(start);
})();
