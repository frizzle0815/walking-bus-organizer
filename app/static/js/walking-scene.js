// SVG aus festen Formen und Farben. Daten aus der Prognose wählen ausschließlich
// Motive und Kleidung aus und gelangen nie als Text oder HTML in die Zeichnung.
globalThis.walkingScene = (() => {
    const SUN = 0,
        CLOUDS = 1,
        WIND = 2,
        RAIN = 3,
        GUST = 4,
        SNOW = 5,
        FOG = 6,
        SHOWER = 7,
        NEUTRAL = 8;
    const SPRING = 0,
        SUMMER = 1,
        AUTUMN = 2,
        WINTER = 3;

    function conditions(date, forecast) {
        // ISO-Datum der ausgewählten Fahrt, unabhängig von der Gerätezeitzone.
        const month = Number(date.slice(5, 7));
        const season = Math.floor(((month + 9) % 12) / 3);
        const data = forecast?.stale ? null : forecast;
        const icon = data?.icon || '';
        const windy = data?.wind_kmh >= 28 || icon === 'wind';
        const wet = data?.precipitation > 0;
        let motif = NEUTRAL;
        if (wet && ['snow', 'mixed'].includes(data.precipitation_type)) motif = SNOW;
        else if (wet && windy) motif = GUST;
        else if (wet) motif = icon.startsWith('partly-cloudy-day') ? SHOWER : RAIN;
        else if (/fog|mist|haze/.test(icon)) motif = FOG;
        else if (windy) motif = WIND;
        else if (icon.startsWith('clear-')) motif = SUN;
        else if (icon) motif = CLOUDS;
        const temperature = data?.temperature_c;
        const cold = motif === SNOW || (temperature == null ? season === WINTER : temperature <= 5);
        const hot = !cold && (temperature == null ? season === SUMMER : temperature >= 19);
        return { season, motif, cold, hot, wet: wet && motif !== SNOW, wind: windy };
    }
    const palettes = [
        {
            sky: '#cbe9fc',
            far: '#bbdbc4',
            hill: '#9dcd94',
            field: '#cee7a5',
            grass: '#609f70',
            leaf: '#84c485',
            leaf2: '#f3adb9',
            flower: '#ef80a1',
        },
        {
            sky: '#bce5fd',
            far: '#a0d4c8',
            hill: '#81c898',
            field: '#c1df92',
            grass: '#4b9874',
            leaf: '#64b88a',
            leaf2: '#a6ce65',
            flower: '#ffcd56',
        },
        {
            sky: '#d1e4f3',
            far: '#d8d6aa',
            hill: '#c1cc91',
            field: '#ecdfa8',
            grass: '#91a36c',
            leaf: '#ef985f',
            leaf2: '#f4c65f',
            flower: '#d96b3d',
        },
        {
            sky: '#bfdcf7',
            far: '#adc7de',
            hill: '#dfebfb',
            field: '#f7fbff',
            grass: '#87aacf',
            leaf: '#81aeb0',
            leaf2: '#49818b',
            flower: '#7c9ace',
        },
    ];
    const ink = '#4c3840';
    let seed = 1;
    function rnd() {
        seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
        return seed / 4294967296;
    }
    const range = (n, f) => Array.from({ length: n }, (_, i) => f(i)).join('');
    const g = (x, y, b, a = 0, s = 1, c = '') =>
        `<g transform="translate(${x} ${y}) rotate(${a}) scale(${s})" class="${c}">${b}</g>`;
    const grp = (cls, b, style = '') => `<g class="${cls}" style="${style}">${b}</g>`;
    const p = (d, f = 'none', s = 'none', w = 1, o = 1) =>
        `<path d="${d}" fill="${f}" stroke="${s}" stroke-width="${w}" opacity="${o}"/>`;
    const l = (d, s = ink, w = 2, o = 1) => p(d, 'none', s, w, o);
    const e = (x, y, r, h, f, s = 'none', w = 1, o = 1) =>
        `<ellipse cx="${x}" cy="${y}" rx="${r}" ry="${h}" fill="${f}" stroke="${s}" stroke-width="${w}" opacity="${o}"/>`;
    const dot = (x, y, r, f, s = 'none', w = 1, o = 1) => e(x, y, r, r, f, s, w, o);
    const rect = (x, y, w, h, r, f, s = 'none', t = 1) =>
        `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${f}" stroke="${s}" stroke-width="${t}"/>`;
    const svg = (body, v = '0 0 800 380') =>
        `<svg viewBox="${v}" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" fill="none" stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;

    function leaf(f) {
        return p('M-10 2 Q-6-10 11-4 Q7 9-10 2', f) + l('M-13 4 L3-2', '#91612f', 1.2, 0.7);
    }
    function petal(f) {
        return range(5, (j) => g(0, 0, e(0, -6, 3.8, 5, f), j * 72)) + dot(0, 0, 3.8, '#ffb83b');
    }
    function tree(x, y, s, c, win = false, back = false) {
        let crown = win
            ? p('M0-114 Q-10-88-30-63 L-16-67 -40-33 -23-37 -45-10 Q1 0 43-12 L21-39 37-36 13-69 25-63Z', c) +
              p(
                  'M0-115 L-22-74 Q-12-79-9-77 L-1-83 8-76 21-74 Z M-29-34 Q-4-42 10-53 Q-2-36-29-34 M-36-12 L-19-24 Q-19-15 13-20Z',
                  '#f3faff',
              )
            : p('M-5-17C-36-10-51-40-35-65C-32-107-3-123 17-103C30-93 29-78 35-70C56-37 34-10 4-17Z', c) +
              p('M-5-17Q-50-14-38-59Q-24-21 34-33Q16-9-5-17', '#356c61', 'none', 0, 0.12) +
              e(-12, -79, 12, 17, 'white', 'none', 0, 0.13) +
              range(9, () => dot(-26 + rnd() * 50, -35 - rnd() * 53, 2 + rnd() * 4, 'white', 'none', 0, 0.23));
        return g(
            x,
            y,
            crown + l('M0 5 Q-1-38 1-64 M-1-19 L19-43 M0-34 L-15-51', back ? '#667e73' : '#746054', 4, 0.78),
            0,
            s,
        );
    }
    function house(x, y, s, f, snow) {
        return g(
            x,
            y,
            rect(-28, -39, 55, 43, 1, '#fffae8') +
                rect(11, -61, 9, 24, 1, '#849c9d') +
                p('M-36-36L0-69 36-36Z', f) +
                (snow ? l('M-36-36L0-69 36-36', 'white', 6) : '') +
                rect(-6, -19, 12, 23, 2, '#83a0b9') +
                rect(-22, -29, 9, 11, 1, '#aed8e4') +
                rect(12, -29, 9, 11, 1, '#aed8e4'),
            0,
            s,
        );
    }
    function cloud(x, y, s, f = 'white') {
        return g(
            x,
            y,
            p('M-79 0 Q-79-25-47-24 C-37-64 20-67 30-28 Q64-39 69-12 Q87-13 90 0 Z', f, 'none', 0, 0.78),
            0,
            s,
        );
    }
    function butterfly() {
        return (
            p('M0 0Q-25-27-15-1Q-20 13-1 6 Q19 13 14-1Q22-27 0 0', '#ffa449', ink, 1.3) +
            l('M0-5V8 M0-4L-4-10M0-4L4-10') +
            dot(9, -4, 2.4, '#ffef9e') +
            dot(-9, -4, 2.4, '#ffef9e')
        );
    }
    function bird() {
        return l('M-11 0 Q-4-2 0 5Q2-2 11-4', '#526b81', 2.4);
    }
    function rainbow() {
        return ['#f08376', '#f2ae57', '#f2d879', '#79c3a4', '#74b1de', '#ab9bd2']
            .map((f, i) =>
                l(`M${56 + 7 * i} 232a${210 - i * 7} ${190 - i * 7} 0 1 1 ${420 - i * 14} 0`, f, 7.6, 0.64),
            )
            .join('');
    }
    // Landschaft und Himmel.
    function garden(season, w, night) {
        const a = palettes[season],
            win = season === WINTER || w === SNOW,
            rain = [RAIN, GUST, SHOWER].includes(w),
            frost = w === SNOW,
            wind = w === WIND || w === GUST;
        let base = night ? '#121e2a' : '#f4f7f9';
        let bg = `<defs><linearGradient id="wb-sky" x2="0" y2="1"><stop stop-color="${base}" stop-opacity="0"/><stop offset=".47" stop-color="${night ? '#304e71' : rain || frost || w === FOG ? '#ccdfeb' : a.sky}" stop-opacity=".85"/><stop offset=".85" stop-color="${night ? '#7590a6' : '#fff5df'}"/></linearGradient><linearGradient id="wb-soft" x2=".22" y2="1"><stop stop-color="#fff" stop-opacity=".08"/><stop offset=".55" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#684238" stop-opacity=".18"/></linearGradient>
 <radialGradient id="wb-cheek"><stop stop-color="#ef7061" stop-opacity=".68"/><stop offset="1" stop-color="#f27165" stop-opacity="0"/></radialGradient></defs>`;
        bg += rect(0, 0, 800, 380, 0, 'url(#wb-sky)');
        if (night)
            bg += range(26, (i) =>
                g(
                    800 * rnd(),
                    30 + 170 * rnd(),
                    p('M0-5L1-1 4 0 1 1 0 5-1 1-4 0-1-1Z', '#fffce4'),
                    0,
                    0.3 + rnd() * 0.8,
                ),
            );
        if (w === SHOWER) bg += rainbow();
        if (w === SUN || w === CLOUDS || w === SHOWER)
            bg += g(
                630,
                83,
                night
                    ? p('M9-26 A28 28 0 1 0 27 3 Q-2 11 9-26', '#fff1bb')
                    : dot(0, 0, 47, '#ffd262', 'none', 1, 0.15) +
                          dot(0, 0, 33, '#ffd059') +
                          range(10, (i) => g(0, 0, l('M0-43v-7', '#f9b743', 3.3), i * 36)),
            );
        let c = night ? '#8aa5bd' : rain || frost ? '#a1bccf' : '#fff';
        bg += grp(
            'drift',
            cloud(105, 86, 0.88, c) +
                cloud(358, 57, 0.48, c) +
                cloud(537, 121, 0.7, c) +
                (w === SUN ? '' : cloud(699, 96, 1.12, c)) +
                cloud(300, 144, 0.57, c),
            'opacity:.67',
        );
        if (!rain && !frost && w !== FOG) bg += g(250, 91, bird(), -7, 0.74) + g(276, 72, bird(), -12, 0.52);
        bg += grp(
            '',
            p('M-8 193Q135 116 274 210Q413 111 600 200Q736 116 810 144V290H-8', win ? '#a4bfd7' : a.far) +
                range(14, (i) =>
                    tree(
                        i * 64,
                        214 + (i % 3) * 6,
                        0.23 + 0.39 * rnd(),
                        i % 2 ? (win ? '#8aaaba' : a.grass) : a.hill,
                        win,
                        true,
                    ),
                ) +
                house(312, 205, 0.57, '#c7816e', win) +
                house(268, 208, 0.42, '#6994a6', win) +
                house(635, 206, 0.41, '#c98e74', win),
            'opacity:.62',
        );
        bg += p('M-8 219Q117 157 336 234Q539 160 800 212L810 332H-8', win ? '#dceafa' : a.hill);
        bg +=
            tree(63, 232, 1.05, win ? '#749d9c' : a.leaf2, win) +
            tree(733, 224, 0.8, win ? '#9cb9bf' : a.leaf2, win) +
            tree(788, 232, 1.39, win ? '#578881' : a.leaf, win) +
            tree(4, 239, 1.69, win ? '#608c9a' : a.leaf, win);
        bg +=
            p('M-5 225 Q200 183 376 238 Q655 177 805 218 L806 390H-5Z', win ? '#f7fbff' : a.field) +
            p('M-5 231 Q190 211 335 248 Q703 180 811 239L810 327L-5 360', win ? '#e7f2ff' : '#fff', 'none', 0, 0.2);
        bg += p(
            'M-5 269 C225 236 433 282 805 248 L809 359 Q576 344 364 363Q111 369-5 342Z',
            win ? '#d8e9f8' : rain ? '#ddd7be' : '#f7e6c6',
        );
        bg += range(90, () =>
            e(800 * rnd(), 271 + 75 * rnd(), 1 + 5 * rnd(), 1.1, rnd() > 0.5 ? '#fff' : '#9d876f', 'none', 1, 0.35),
        );
        if (w === FOG)
            bg += grp(
                'drift',
                range(8, (i) => e(rnd() * 780, 100 + i * 23, 85 + 80 * rnd(), 14, '#fff', 'none', 0, 0.38)),
            );
        if (wind)
            bg += grp(
                'drift',
                l(
                    'M55 115h127c37 0 21-31 6-16M24 128h105q45 0 22 17M509 97h70q28 0 19-16q-7-7-13 0M495 108h48',
                    '#fdfefe',
                    4,
                    0.9,
                ),
            );
        if (rain)
            bg += range(5, (i) =>
                g(
                    55 + i * 178,
                    316 + Math.sin(i * 2) * 17,
                    e(0, 0, 68, 9, '#a8cddf') + l('M-51 -2q33-5 58-2M14 4l29-1', '#f4f9ff', 2.5),
                ),
            );
        return bg;
    }
    // Jacke, Haare, Rucksack, Hautton und Hose der sechs Kinder.
    const people = [
        ['#e46241', '#553930', '#f4ac42', '#efae7e', '#3d678a'],
        ['#80bb68', '#653930', '#338d96', '#f8c298', '#31566f'],
        ['#f5ad36', '#693b32', '#ee725d', '#ffd1a4', '#49668a'],
        ['#ef7462', '#5a3b30', '#7764a2', '#be7950', '#395577'],
        ['#3c95ad', '#523236', '#e88751', '#f9b992', '#315471'],
        ['#ef5950', '#8c462d', '#398b90', '#ffd0a6', '#316794'],
    ];
    function hair(i, h) {
        const shapes = [
            'M-32 1Q-41-33-10-37Q13-51 35-20Q28-14 16-21Q0-8-16-9L-26 5Z',
            'M-30 6Q-44-44 4-40Q31-38 37-15Q26-10 15-24Q5-10-20-10L-24 4Z',
            'M-32 4Q-38-38 0-38Q36-41 37-12Q20-13 12-24Q1-12-17-12L-28 4Z',
            'M-33 10Q-43-42 6-37Q32-42 37-14Q31-7 21-15L14-12L7-18L-5-11L-17-14Z',
            'M-32 9 Q-45-39-5-38Q21-40 37-19Q30-11 13-21Q-3-7-20-9Z',
            'M-33 4L-40-18L-32-14L-41-31L-24-26L-28-44L-8-34L-6-43L1-36L14-43L15-35L32-35L29-27L42-23L31-18L36-9L19-17L17-11L6-19L-5-14L-12-20L-20-6L-25-10L-25 3Z',
        ];
        return (
            p(shapes[i], h, ink, 2.1) +
            l(
                i === 5 ? 'M-28-25L-19-20M-14-29L-8-23M4-29L11-26' : 'M-24-18Q-19-31-5-31M1-32L9-31',
                '#ffcf9c',
                3,
                0.43,
            )
        );
    }
    function face(i, { cold, hat, shades, look = 0, gust, waving, gesture }) {
        let [shirt, h, accent, skin] = people[i];
        if (i === 5) h = '#d86230';
        let b = '';
        if (i === 0 || i === 2 || i === 4)
            b += g(
                -28,
                -20,
                p('M8-7Q-12-28-32-3Q-27 4-39 13Q-18 17-11 8Q-4-1 9 2Z', h, ink, 2) +
                    l('M-25 5Q-17-10-6-6', '#fff0ad', 2.4, 0.4) +
                    dot(-2, -5, 6, accent, ink, 1.5),
                i === 2 ? 18 : -20,
            );
        if (i === 3)
            b += range(12, (j) =>
                dot(37 * Math.cos(j * 0.47), 35 * Math.sin(j * 0.47) - 6, 10 + (j % 3), h, ink, 1.9),
            );
        b +=
            p('M-31-7C-26-41 23-39 32-10C47 30 9 42-16 29Q-35 22-31-7Z', skin, ink, 2.2) +
            p('M-30 6Q-8 39 31 16Q17 36-9 31Q-27 27-30 6', '#c35039', 'none', 0, 0.17);
        b += e(-17, 11, 14, 10, 'url(#wb-cheek)') + e(29, 9, 10, 9, 'url(#wb-cheek)');
        b += hair(i, h);
        if (i === 3) b += range(7, (j) => dot(-31 + 10 * j, -14 - Math.sin(j * 0.5) * 7, 8 + (j % 3), h));
        if (i === 2 && !cold) b += dot(-13, -40, 13, '#dfa134', ink, 2) + l('M-26-33l18 1', '#ef6650', 5);
        b += e(-30, 7, 7, 8, skin, ink, 2) + l('M-33 6q4-3 6 3', '#ba6655', 1.8);
        if (shades)
            b +=
                p('M-13-5 H8 Q10 13-1 12Q-12 11-13-5 M14-5 H35 Q34 12 24 11Q14 12 14-5', '#30485e', ink, 2) +
                l('M8-3h6 M-13-4L-26 1') +
                l('M-7 2l6-4 M20 2l5-4', 'white', 2);
        else {
            let eyes = '';
            for (let x of [-3, 21]) {
                if (!waving && (i === 2 || (i === 5 && look))) eyes += l(`M${x - 6} 4q6-10 12-1`, ink, 3.2);
                else
                    eyes +=
                        e(x, 1, 7.7, 9, '#fffcf4', ink, 1.7) +
                        e(x + 2, 1 - look * 2, 3.6, 5, '#352932') +
                        dot(x + 3, -1 - look * 2, 1.4, 'white');
            }
            // Beim Kichern nur die Augen wechseln. Die Brille bleibt darüber sichtbar.
            if (waving) {
                b += grp('eyes-open', eyes) + grp('eyes-closed', l('M-10 4Q-4 -5 3 3 M14 3Q20 -6 28 2', ink, 4));
            } else b += grp('blink', eyes);
            if (i === 4)
                b +=
                    dot(-3, 1, 12, 'none', ink, 2.5) +
                    dot(22, 1, 11.5, 'none', ink, 2.5) +
                    l('M-15-1L-26 1M9 0L11 0', ink, 2);
        }
        b += l('M11 6q6 2 1 4', '#a0533c', 1.7);
        const smile =
            i === 1 || i === 4
                ? l('M0 16Q9 25 21 15M-1 17L1 14', ink, 2.4)
                : p('M-2 15Q10 19 22 13Q14 34-2 15', '#6b3640', ink, 1.8) +
                  p('M4 20Q11 18 16 20Q10 25 4 20', '#ff9186');
        b += gust ? grp('smile', smile) + grp('surprise', e(10, 19, 6, 7, '#6b3640', ink, 2)) : smile;
        if (i === 5 || i === 2)
            b += dot(-16, 10, 1, '#b6553f') + dot(-11, 12, 1, '#b6553f') + dot(-13, 8, 1, '#b6553f');
        if (gesture === 'tongue') {
            b += grp('peek-tongue', p('M5 18Q11 20 17 17L17 24Q13 35 6 26Z', '#ee8590', '#743e49', 1.7)
                + l('M11 19l1 5', '#b65560', 1.2));
        }
        let headwear = '';
        if (cold)
            headwear =
                p('M-35-9Q-36-48-2-47Q29-48 34-19Z', accent, ink, 2) +
                p('M-37-15Q-2-29 34-21L37-12Q4-17-35-3Z', shirt, ink, 2) +
                l('M-20-24Q-19-38-11-43 M-6-27Q-7-41-5-46M8-27L4-44', '#fff', 2, 0.45) +
                dot(-11, -49, 10, '#fff6df', ink, 1.8);
        else if (hat || i === 0)
            headwear =
                p('M-37-9Q-31-45 0-42Q27-44 33-20Q-11-19-37-9Z', shirt, ink, 2.1) +
                p('M2-16Q27-30 48-20Q53-12 2-16', accent, ink, 2) +
                l('M-13-19Q-12-31-1-40', ink, 1.4, 0.5) +
                dot(-1, -42, 3, accent, ink);
        b += gesture === 'hat' ? grp('peek-hat', headwear) : headwear;
        return b;
    }
    function umbrella(col, other, held = false) {
        return (
            l(held ? 'M0-57V48q0 12 9 8q5-2 4-7' : 'M0-57V12q0 12 9 8q5-2 4-7', ink, 4) +
            l('M0-60v-45', ink, 4) +
            canopy(col, other)
        );
    }
    function canopy(col, other) {
        return (
            p('M-71-52Q-67-93 0-99Q56-98 71-52Q50-65 36-51Q14-62 0-50Q-15-62-35-51Q-52-64-71-52Z', col, ink, 2.4) +
            p(
                'M-36-52Q-36-85 0-98Q-14-87 0-51Q-15-63-36-52M36-52Q38-85 0-98Q52-97 70-52Q52-62 36-52',
                other,
                ink,
                1.6,
            ) +
            l('M-58-69Q-52-79-39-84 M14-89L21-84', '#fff', 4, 0.48) +
            dot(0, -101, 3, ink)
        );
    }
    function pinwheel() {
        return (
            l('M0 5V-39', ink, 3) +
            g(
                0,
                -39,
                grp(
                    'spin',
                    ['#f66958', '#ffbf43', '#42aaa0', '#6089cf']
                        .map((col, i) =>
                            g(
                                0,
                                0,
                                p('M0 0L-5-22Q21-17 0 0', col, ink, 1.4) +
                                    p('M0 0L-5-22L3-10', '#fff', 'none', 0, 0.34),
                                90 * i,
                            ),
                        )
                        .join('') + dot(0, 0, 4, '#ffe690', ink, 1.3),
                ),
            )
        );
    }
    function child(i, { cold, hot, wet, wind, prop, jump, look, raise, climb, glide, gust }) {
        const [shirt, h, accent, skin, pants] = people[i],
            headY = cold ? -107 : -103;
        const boot = wet || cold,
            short = hot && !boot,
            flip = [1, -1, 1, -1, 1, -1][i];
        let back = '',
            front = '';
        function leg(side) {
            const far = side < 0,
                x = side * 10;
            let b =
                l('M0-2V22', skin, 9) +
                l(short ? 'M0-2V9' : 'M0-2V23', ink, 15) +
                l(short ? 'M0-2V9' : 'M0-2V23', pants, 11);
            if (short) b += l('M0 19v4', 'white', 9);
            const bootcol = boot ? accent : shirt;
            b += g(
                0,
                24,
                p(boot ? 'M-7-13h14L6-2Q19-2 18 6H-8Z' : 'M-7-3L5-4Q20-4 18 6H-8Z', bootcol, ink, 2.2) +
                    l('M-6 3H16', '#fffbeb', 3) +
                    l(boot ? 'M-6-10H6' : 'M5-1L7-3', '#fff7cf', 2),
                far ? 12 : -9,
            );
            return g(
                x,
                -31,
                b,
                climb ? (far ? 49 : -46) : far ? (jump ? 66 : 34 + flip * 10) : jump ? -52 : -28 + flip * 13,
            );
        }
        if (climb) back += grp('step', leg(-1)) + grp('step other', leg(1));
        else if (glide) back += grp('swing-leg', leg(-1)) + grp('swing-leg other', leg(1));
        else back += leg(-1) + leg(1);
        back += g(
            -21,
            -55,
            rect(-15, -12, 24, 34, 8, accent, ink, 2.3) +
                rect(-19, -1, 10, 17, 3, accent, ink, 2) +
                l('M-15 4h6', '#fffcda', 3),
            9,
        );
        function arm(far) {
            let coords = far ? [34, -62] : [-33, -45];
            if (far && prop) coords = [39, -66];
            if (far && raise) coords = [44, -87];
            if (!far && jump) coords = [-45, -71];
            if (climb || glide) coords = [42, -94];
            const [x, y] = coords,
                x0 = far ? 16 : -14,
                xc = far ? 29 : -25,
                yc = far ? -49 : jump ? -59 : -48;
            const d = `M${x0}-62 Q${xc} ${yc} ${x} ${y}`;
            return (
                l(d, ink, 14) +
                l(d, short ? skin : shirt, 10) +
                (short ? l(`M${x0}-62L${far ? 22 : -21}-56`, shirt, 13) : '') +
                dot(x, y, 6.6, cold ? accent : skin, ink, 1.8) +
                dot(x + (far ? -4 : 4), y - 4, 2.9, cold ? accent : skin)
            );
        }
        if (glide) {
            // Der Griff bleibt beim Umklappen des Schirms in der Hand.
            back += l('M3-220L43-91q6 16 13 3', ink, 5);
            back += g(0, -117, grp('canopy', canopy(shirt, '#fff0ac')));
        }
        back += climb ? grp('grip', arm(true)) : arm(true);
        if (prop === 'umbrella') back += g(39, -66, g(0, -37, umbrella(shirt, accent, true)), wind ? 1 : -12, 1.03);
        let body =
            p('M-14-73Q-28-60-23-32Q-5-26 24-32L21-56Q20-71 12-74Z', shirt, ink, 2.4) +
            p('M-24-63L18-63L24-32Q0-27-23-32Z', 'url(#wb-soft)');
        if (cold || wet)
            body +=
                l('M9-63L11-33', ink, 1.7) +
                l('M-20-43L-6-41M15-41L20-44', '#fff7d3', 3.4, 0.8) +
                l('M-20-37L-9-36', ink, 1.5);
        else if (i % 2 === 0) body += l('M-19-48L21-48M-20-40L22-40', '#fff3dc', 4);
        else body += p('M8-57L11-51L18-50L13-45L13-39L8-42L2-39L3-45L-2-50L5-51Z', '#ffebad');
        body += l('M-17-66Q-4-57-14-39', ink, 6) + l('M-17-66Q-4-57-14-39', accent, 3.6);
        if (cold || wind)
            body +=
                p('M-16-70Q-42-78-63-63L-55-58L-56-51Q-35-70-11-61Z', accent, ink, 1.8) +
                p('M-21-76 Q-1-68 20-76L21-64Q-2-58-21-66Z', accent, ink, 2);
        if (wet && !cold) body += e(-6, -99, 38, 38, shirt, ink, 2.3);
        if (climb || glide) {
            // Die freie Hand winkt am Ziel.
            const hand = cold ? accent : skin;
            const sleeve = short ? skin : shirt;
            const wave = 'M-14-62Q-38-50-42-85';
            front += grp('wave', l(wave, ink, 14) + l(wave, sleeve, 10) + dot(-42, -86, 8, hand, ink, 2));
        } else front += arm(false);
        if (prop === 'pinwheel') front += g(39, -66, pinwheel(), 15);
        if (prop === 'lamp')
            front += g(
                39,
                -66,
                l('M-8 19Q0-8 8 19') +
                    dot(0, 27, 34, '#ffd64b', 'none', 0, 0.26) +
                    rect(-9, 13, 18, 23, 3, '#ffdf69', ink, 2) +
                    rect(-12, 10, 24, 5, 2, accent, ink, 2) +
                    l('M-3 17v12', '#ffffda', 4),
            );
        if (prop === 'flower')
            front += g(39, -66, l('M0 2L5-25', '#59805c', 3) + g(5, -27, petal('#fffefa'), 0, 1.3));
        if (prop === 'balloon')
            front += g(
                39,
                -66,
                l('M0 4Q-7-22 12-45T19-88', ink, 1.6) +
                    g(
                        19,
                        -90,
                        grp(
                            'sway',
                            p('M0 0C-51-45 34-65 0 0', '#e96056', ink, 2) +
                                l('M-9-23Q-10-30-4-33', 'white', 3, 0.7) +
                                p('M0-1L-3 4H4Z', ink),
                        ),
                    ),
            );
        const head = g(
            0,
            headY,
            grp(
                'nod',
                face(i, { cold, hat: hot && i === 5, shades: hot && (i === 1 || i === 5), look, gust }),
                climb || glide ? '' : `animation-delay:-${i * 1.3}s`,
            ),
            look ? -19 : i % 2 ? 7 : -5,
        );
        return back + body + head + front;
    }
    function duck(small = false) {
        return (
            p('M-15-2 Q-6 2 2-3C2-23 27-16 14-1C14 14-14 13-15-2', small ? '#ffcd49' : '#fffbdf', ink, 1.9) +
            dot(12, -8, 1.8, ink) +
            p('M16-8L24-5L16-3Z', '#f59434', ink, 1.2) +
            l('M-8 1Q-2 7 3 2', '#e1ab52', 2.4) +
            l('M-4 9L-6 13H-3M5 8L9 12H12', '#df812c', 2)
        );
    }
    function snowman() {
        return (
            dot(0, -24, 24, '#fcfcff', '#678cb1', 2) +
            l('M20-32L36-52M28-40L28-51M-22-32L-34-43', '#746054', 3) +
            dot(0, -58, 18, '#fffdfe', '#678cb1', 2) +
            l('M-16-43Q0-38 16-43 M-12-41L-17-25', '#ed715a', 7) +
            dot(1, -29, 2.8, ink) +
            dot(1, -17, 2.8, ink) +
            dot(-10, -61, 2.5, ink) +
            dot(2, -61, 2.5, ink) +
            p('M-5-57L-26-53L-5-52', '#ed8534', ink, 1.2) +
            p('M-18-68Q-8-96 15-73Z', '#5385be', ink, 1.5) +
            dot(5, -84, 5, 'white')
        );
    }
    function kite() {
        return (
            l('M0 0Q72-25 16-63Q-38-97 21-154', ink, 1.8) +
            g(
                21,
                -154,
                grp(
                    'sway',
                    p('M0 12L-35-46L0-71L35-46Z', '#f56e5b', ink, 2) +
                        p('M0 12V-46H35L0-71V-46H-35Z', '#ffce54', ink, 1.7) +
                        dot(-9, -36, 3, ink) +
                        dot(9, -36, 3, ink) +
                        l('M-5-29Q0-24 6-29'),
                ),
                -19,
            ) +
            range(3, (i) =>
                g(
                    [8, -4, 4][i],
                    [-70, -98, -124][i],
                    p('M-9-5L8 4V-5L-9 5Z', ['#ee705e', '#419cbd', '#f2ac42'][i]),
                    30 - i * 30,
                ),
            )
        );
    }
    // Die hintere Reihe zuerst zeichnen, dann die Kinder im Vordergrund.
    function scene({ season: s, motif: w, cold, hot, wet, wind }, night) {
        seed = 314 + w * 22 + s;
        let a = palettes[s],
            snow = w === SNOW,
            win = s === WINTER || snow;
        let bg = garden(s, w, night),
            cast = '',
            fx = '',
            strip = '';
        const line = [
            [93, 308, 0.9],
            [205, 291, 0.81],
            [304, 321, 1.03],
            [416, 297, 0.89],
            [521, 319, 0.93],
            [654, 301, 1],
        ];
        let props = [null, null, null, null, null, null];
        if (wet) props = ['umbrella', null, 'umbrella', null, w === GUST ? null : 'umbrella', null];
        if (w === FOG) props = ['lamp', null, 'lamp', null, 'lamp', null];
        if (w === SUN)
            props = [hot ? 'pinwheel' : null, null, s === SPRING ? 'flower' : 'pinwheel', null, null, null];
        if (w === CLOUDS) props = [null, null, 'balloon', null, null, 'pinwheel'];
        if (w === WIND) props = ['pinwheel', null, null, 'kite', 'pinwheel', null];
        if (w === GUST) {
            cast += g(671, 118, grp('fly', umbrella('#f07868', '#ffe4b2')), 42, 0.93);
            cast += l('M614 118q-36-5-51 9m47 2-23 9', '#768da0', 2.4, 0.75);
        }
        if (w === WIND) cast += g(446, 242, kite(), 12, 0.92);
        if (w === SUN && !win)
            cast +=
                g(723, 188, grp('flutter', butterfly()), 22, 0.81) +
                l('M728 197q31 14 18 39q-18 17-11-6t32-9', '#745343', 1, 0.6).replace(
                    '<path',
                    '<path stroke-dasharray="3 7"',
                );
        if (win) cast += g(751, 316, snowman(), 6, 1.05);
        if ((wet || s === SPRING) && !win)
            cast +=
                g(743, 312, grp('nod', duck()), 0, 0.94) +
                g(710, 329, duck(true), -8, 0.64) +
                g(678, 336, duck(true), -8, 0.49);
        if (s === SUMMER && w === CLOUDS) cast += g(727, 321, grp('nod', duck()), -7, 0.85);
        for (let j of [1, 3, 5, 0, 2, 4]) {
            const [x, y, z] = line[j],
                jump = (j === 3 && wet) || (j === 5 && wind) || (j === 1 && snow);
            cast += e(x, y - 1, 39, 6, '#535571', 'none', 0, 0.17);
            cast += g(
                x,
                y - (jump ? 13 : 0),
                grp(
                    jump ? 'hop' : 'walk',
                    child(j, {
                        cold,
                        hot,
                        wet,
                        wind,
                        prop: props[j],
                        jump,
                        look: (j === 5 && w !== FOG) || (j === 3 && (wind || snow)),
                        raise: j === 5 || (j === 3 && snow) || (j === 1 && wet),
                    }),
                    `animation-delay:-${j * 0.86}s`,
                ),
                j === 3 ? 4 : j === 5 ? -6 : 0,
                z,
            );
            if (wet && (j === 2 || j === 3 || j === 0))
                fx += g(
                    x + 5,
                    y - 7,
                    grp(
                        'splash',
                        p('M-3 5Q-57-32-37-4Q-62-12-52 4ZM7 5Q54-44 42-11Q64-23 55 3Z', '#88bedf', '#fff', 1.8) +
                            dot(-42, -21, 4.3, '#88bedf') +
                            dot(52, -24, 3.8, '#88bedf'),
                    ),
                    -3,
                    0.74,
                );
        }
        strip +=
            p('M-5 323Q116 369 301 348Q547 319 804 341V387H-5Z', win ? '#edf6ff' : a.field) +
            p('M-5 362Q113 334 336 364Q539 388 808 332V390H-5Z', win ? '#fff' : a.hill, 'none', 1, 0.72);
        if (snow) strip += range(12, (i) => e(rnd() * 800, 350 + 28 * rnd(), 12, 2.4, '#cbdff5', 'none', 0, 0.7));
        strip += range(52, (i) => {
            let x = rnd() * 800,
                y = 346 + rnd() * 40;
            return g(
                x,
                y,
                l('M-6 2l-5-9M-2 2L1-11M2 3L8-5', a.grass, 2.5, 0.75) +
                    (i % 4 === 0 && !win ? g(3, -14, petal(i % 8 === 0 ? a.flower : '#fffcf0'), 7, 0.62) : '') +
                    (i % 4 === 3 && s === AUTUMN && !win ? g(0, -2, leaf(a.leaf), 30) : ''),
                rnd() * 30 - 15,
                0.52 + rnd() * 0.8,
            );
        });
        if (s === AUTUMN && !win)
            strip += range(9, (i) =>
                g(i * 96 + 12, 322 + 17 * rnd(), leaf(i % 2 ? a.leaf : '#d3684f'), rnd() * 140, 0.8),
            );
        if (wet || snow)
            bg += range(snow ? 50 : 46, (i) => {
                const x = rnd() * 910 - 45,
                    y = rnd() * 233 + 36;
                const obj = snow
                    ? dot(0, 0, rnd() * 4.6 + 1.6, '#fff', '#b3cde5', 0.7)
                    : l(wind ? 'M6-4L-6 8' : 'M0 0L-3 11', '#648db3', 2.4, 0.78);
                return g(
                    x,
                    y,
                    grp(
                        snow ? 'flake' : 'rain',
                        obj,
                        `animation-delay:-${rnd() * 5}s;opacity:${y < 145 ? 0.84 : 0.46}`,
                    ),
                );
            });
        if ((s === SPRING || s === AUTUMN || wind) && !snow)
            bg += range(wind ? 14 : 7, (i) =>
                g(
                    785 * rnd(),
                    50 + rnd() * 211,
                    grp(
                        'fall',
                        s === SPRING ? e(0, 0, 7, 3.8, '#f79db6') : leaf(i % 2 ? a.leaf : a.leaf2),
                        `animation-delay:-${rnd() * 7}s`,
                    ),
                    i * 37,
                    0.42 + rnd() * 0.5,
                ),
            );
        if (night)
            fx += range(12, (i) =>
                g(
                    800 * rnd(),
                    128 + rnd() * 202,
                    grp(
                        'twinkle',
                        dot(0, 0, 7, '#ffe87e', 'none', 1, 0.2) + dot(0, 0, 2.5, '#fff7b2'),
                        `animation-delay:-${rnd() * 3}s`,
                    ),
                ),
            );
        return svg(
            bg +
                cast +
                strip +
                (night ? rect(0, 0, 800, 380, 0, 'url(#wb-twilight)') : '') +
                fx +
                `<defs><linearGradient id="wb-twilight" x2="0" y2="1"><stop stop-color="#14213c" stop-opacity="0"/><stop offset=".46" stop-color="#182b4b" stop-opacity=".4"/><stop offset="1" stop-color="#0e1e37" stop-opacity=".52"/></linearGradient></defs>`,
        );
    }
    // Die Illustration erst nach der Teilnehmerliste aufbauen. Bei gleicher Szene
    // weder den SVG-Baum ersetzen noch laufende Animationen zurücksetzen.
    const host = document.getElementById('walking-scene');
    const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
    const blinkTimers = new Map();
    function planBlink(eyes, first = false) {
        // Jedes Kind startet unabhängig und würfelt nach jedem Blinzeln neu.
        const delay = first ? 500 + Math.random() * 5500 : 4000 + Math.random() * 4000;
        const timer = setTimeout(() => eyes.classList.add('blinking'), delay);
        blinkTimers.set(eyes, timer);
    }
    function stopBlinks() {
        blinkTimers.forEach((timer, eyes) => {
            clearTimeout(timer);
            eyes.classList.remove('blinking');
        });
        blinkTimers.clear();
    }
    function startBlinks() {
        if (blinkTimers.size || document.hidden || reducedMotion.matches || host.classList.contains('out-of-view')) return;
        host.querySelectorAll('.blink').forEach((eyes) => planBlink(eyes, true));
    }
    let current, lastKey;
    function paint() {
        if (!current || document.hidden) return;
        const night = document.documentElement.dataset.bsTheme === 'dark';
        const key = JSON.stringify([current, night]);
        if (key !== lastKey) {
            stopBlinks();
            host.innerHTML = scene(current, night);
            lastKey = key;
        }
        startBlinks();
    }
    const stations = document.getElementById('stations');
    const showcase = stations?.dataset?.showcase === 'true';
    let inView = !showcase || !('IntersectionObserver' in window);
    let selectedDate, peekTimer, nextPeek, visitor, removalTimer;
    let lastStation, lastChild, lastPosition;

    const gestures = ['wave', 'kiss', 'startle', 'hat', 'tongue'];
    let remainingGestures = [], lastGesture;
    function nextGesture() {
        if (!remainingGestures.length) remainingGestures = gestures.slice();
        const choices = remainingGestures.filter(gesture => gesture !== lastGesture);
        lastGesture = choices[Math.floor(Math.random() * choices.length)];
        remainingGestures.splice(remainingGestures.indexOf(lastGesture), 1);
        return lastGesture;
    }

    function render(date, forecast) {
        if (!date) return;
        const dayChanged = selectedDate && selectedDate !== date;
        selectedDate = date;
        current = conditions(date, forecast);
        requestAnimationFrame(paint);
        planPeek(dayChanged);
    }

    function regularDelay() {
        return showcase ? 8000 + Math.random() * 4000 : 25000 + Math.random() * 25000;
    }

    function schedulePeek(delay) {
        // Ein Tageswechsel darf ein geplantes Winken vorziehen, nie verzögern.
        const due = Date.now() + delay;
        if (peekTimer !== undefined && nextPeek <= due) return;
        clearTimeout(peekTimer);
        nextPeek = due;
        peekTimer = setTimeout(peekOut, delay);
    }

    function planPeek(dayChanged = false) {
        if (!stations || !current || !inView || document.hidden || reducedMotion.matches) return;
        if (peekTimer === undefined) {
            if (showcase) schedulePeek(600 + Math.random() * 600);
            else schedulePeek(Math.random() < 0.6 ? 1000 + Math.random() * 2000 : regularDelay());
        } else if (dayChanged && !showcase && Math.random() < 0.2) {
            schedulePeek(1000 + Math.random() * 2000);
        }
    }

    function stopPeeks() {
        clearTimeout(peekTimer);
        peekTimer = undefined;
        clearTimeout(removalTimer);
        visitor?.remove();
        visitor = null;
    }

    function peekOut() {
        peekTimer = undefined;
        if (document.hidden || reducedMotion.matches || !inView) return;
        if (visitor || document.querySelector('.station-climber, dialog[open], .offcanvas.show, .offcanvas.showing')) {
            schedulePeek(2000);
            return;
        }
        const headers = [...document.querySelectorAll('#stations [data-station-id] > .station-header')].filter(
            (header) => {
                const { top, bottom, left, width } = header.getBoundingClientRect();
                // Auch bei geöffneter Kalenderansicht oder verdeckter Station aussetzen.
                return (
                    top >= 35 &&
                    bottom <= window.innerHeight &&
                    header.contains(document.elementFromPoint(left + width / 2, top + 2))
                );
            },
        );
        if (!headers.length) {
            schedulePeek(stations.querySelector('.station-header') ? 2000 : regularDelay());
            return;
        }
        const choices = headers.length > 1
            ? headers.filter(header => header.parentElement.dataset.stationId !== lastStation)
            : headers;
        const header = choices[Math.floor(Math.random() * choices.length)];
        lastStation = header.parentElement.dataset.stationId;
        // Jeweils ein anderes Kind und mindestens 24 Prozentpunkte Abstand.
        const who = lastChild === undefined
            ? Math.floor(Math.random() * people.length)
            : (lastChild + 1 + Math.floor(Math.random() * (people.length - 1))) % people.length;
        lastChild = who;
        lastPosition = lastPosition === undefined
            ? Math.random() * 72
            : (lastPosition + 24 + Math.random() * 24) % 72;
        const [shirt, , accent, skin] = people[who];
        const hand =
            l('M52 37L53 15', shirt, 12) +
            p(
                'M44 21Q34 8 40 6L45 10L43 -3Q46 -9 49 -2L51 3L52 -7Q55 -13 58 -6L58 2L63 -3Q70 -6 67 5L64 17Q58 27 44 21Z',
                current.cold ? accent : skin,
                ink,
                2.5,
            );
        const gesture = nextGesture();
        const head = face(who, {
            cold: current.cold, hat: gesture === 'hat' || (current.hot && who === 5),
            gust: gesture === 'startle' || gesture === 'kiss', waving: true, gesture,
        });
        let figure = g(-7, 0, head, -7) + grp('hello', hand);
        if (gesture === 'startle') figure += grp('peek-left', g(14, 8, `<g transform="scale(-.8 .8)">${hand}</g>`));
        if (gesture === 'kiss') figure += grp('peek-heart',
            p('M0 3C-12-5-7-13 0-7C8-14 14-6 0 3Z', '#e97278', '#863e4b', 1.5));
        const duration = gesture === 'tongue' ? 2700 : 5000;
        const node = document.createElement('span');
        node.className = 'station-visitor visit-' + gesture;
        node.setAttribute('aria-hidden', 'true');
        node.style.left = 16 + lastPosition + '%';
        node.style.setProperty('--visit-duration', duration + 'ms');
        node.innerHTML = svg(grp('giggle', figure), '-80 -62 160 91');
        visitor = node;
        header.append(node);
        removalTimer = setTimeout(() => {
            node.remove();
            visitor = null;
        }, duration + 200);
        schedulePeek(regularDelay());
    }

    function stopAnimations() {
        stopBlinks();
        stopPeeks();
        document.querySelectorAll('.station-climber').forEach((node) => node.remove());
    }
    // Schirm und Ausrutscher sind bei jedem Wetter möglich. Bei Regen
    // bleiben 40 % für den Schirm, 30 % fürs Abrutschen und 30 % fürs Klettern.
    function pickMotion({ wet, wind, motif }) {
        const roll = Math.random();
        const umbrellaChance = wet || wind ? 0.4 : 0.2;
        if (roll < umbrellaChance) return wind ? 'gust' : 'glide';
        if (roll < umbrellaChance + (wet || motif === SNOW ? 0.3 : 0.1)) return 'slip';
        return ['climb', 'bound', 'peek'][Math.floor(Math.random() * 3)];
    }

    function climb(card) {
        if (!current || document.hidden || reducedMotion.matches) return;
        visitor?.remove();
        const node = document.createElement('span');
        node.className = 'station-climber';
        node.setAttribute('aria-hidden', 'true');
        const who = Math.floor(Math.random() * people.length);
        const motion = pickMotion(current);
        const glide = motion === 'glide' || motion === 'gust';
        node.classList.add(motion);
        const figure = child(who, { ...current, climb: !glide, glide, gust: motion === 'gust', look: true });
        node.innerHTML = svg(figure, glide ? '-78 -227 156 238' : '-68 -175 132 186');
        card.append(node);
        // Aufräumen auch bei deaktivierten oder abgebrochenen CSS-Animationen.
        setTimeout(() => node.remove(), 3700);
    }

    if (host) {
        host.addEventListener('animationend', ({ animationName, target }) => {
            if (animationName === 'wb-blink' && blinkTimers.has(target)) {
                target.classList.remove('blinking');
                planBlink(target);
            }
        });
        reducedMotion.addEventListener?.('change', () => {
            if (reducedMotion.matches) stopAnimations();
            else {
                startBlinks();
                planPeek();
            }
        });
        new MutationObserver(paint).observe(document.documentElement, {
            attributes: true,
            attributeFilter: ['data-bs-theme'],
        });
        if ('IntersectionObserver' in window) {
            const observer = new IntersectionObserver(([entry]) => {
                host.classList.toggle('out-of-view', !entry.isIntersecting);
                if (entry.isIntersecting) startBlinks();
                else stopBlinks();
            });
            observer.observe(host);
            // Die Demo wird im iframe oft schon vor dem Scrollen geladen.
            if (showcase) {
                new IntersectionObserver(([entry]) => {
                    inView = entry.isIntersecting;
                    if (inView) planPeek();
                    else stopPeeks();
                }).observe(stations);
            }
        }
        document.addEventListener('visibilitychange', () => {
            if (document.hidden) stopAnimations();
            else {
                paint();
                planPeek();
            }
        });
        window.addEventListener('pagehide', stopAnimations);
        window.addEventListener('pageshow', () => {
            startBlinks();
            planPeek();
        });
        if (typeof globalDailyStatus !== 'undefined' && globalDailyStatus) {
            render(globalDailyStatus.currentDate, globalDailyStatus.weather?.data);
        }
    }
    return { render, climb, conditions };
})();
