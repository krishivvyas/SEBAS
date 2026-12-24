/* Sebas, the ink butler: a pen-and-ink portrait drawn as SVG at load time (seeded, so it is
   the same drawing every launch). app.js animates it through data attributes on #bust. */
"use strict";

// ---------------------------------------------------------------- helpers
function rng(seed) { return () => { seed |= 0; seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
const K = 0.5523;
const ell = (cx, cy, rx, ry) => `M${cx - rx} ${cy} C${cx - rx} ${cy - K * ry} ${cx - K * rx} ${cy - ry} ${cx} ${cy - ry} C${cx + K * rx} ${cy - ry} ${cx + rx} ${cy - K * ry} ${cx + rx} ${cy} C${cx + rx} ${cy + K * ry} ${cx + K * rx} ${cy + ry} ${cx} ${cy + ry} C${cx - K * rx} ${cy + ry} ${cx - rx} ${cy + K * ry} ${cx - rx} ${cy}Z`;
const mirror = d => d.replace(/(-?\d+\.?\d*)\s+(-?\d+\.?\d*)/g, (m, x, y) => `${(500 - x).toFixed(1)} ${y}`);
function bbox(d) {
  const n = d.match(/-?\d+\.?\d*/g).map(Number); let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
  for (let i = 0; i + 1 < n.length; i += 2) { x0 = Math.min(x0, n[i]); x1 = Math.max(x1, n[i]); y0 = Math.min(y0, n[i + 1]); y1 = Math.max(y1, n[i + 1]); }
  return [x0, y0, x1, y1];
}

function Builder(P, R) {
  let uid = 0;
  const B = {
    defs: [],
    k: (d, w = 1.4, extra = '') => `<path class="k" d="${d}" stroke-width="${w}" ${extra}/>`,
    paper: d => `<path class="paper" d="${d}"/>`,
    fill: (d, c, o) => `<path d="${d}" fill="${c}" opacity="${o}"/>`,
    wash: (d, c, o) => `<path d="${d}" fill="${c}" opacity="${o}" filter="url(#${P}wash)" transform="translate(1.6 1.1)"/>`,
    // hand hatching: broken parallel strokes, layered for darker tones, clipped to the region
    hatch(d, tone, angle = 45, sp = 4.3, op = .8, w = .7) {
      const id = `${P}c${uid++}`;
      B.defs.push(`<clipPath id="${id}"><path d="${d}"/></clipPath>`);
      const [x0, y0, x1, y1] = bbox(d), cx = (x0 + x1) / 2, cy = (y0 + y1) / 2, Rr = Math.hypot(x1 - x0, y1 - y0) / 2 + 4;
      const offs = [0, 90, 40, -40, 15];
      let out = '';
      for (let L = 0; L < Math.min(tone, offs.length); L++) {
        const a = (angle + offs[L] + (R() - .5) * 4) * Math.PI / 180, u = [Math.cos(a), Math.sin(a)], n = [-u[1], u[0]];
        let s = '';
        const spL = sp * (L ? 1.08 : 1);
        for (let o = -Rr + R() * spL; o < Rr; o += spL * (0.85 + R() * 0.3)) {
          let t = -Rr - R() * 30;
          while (t < Rr) {
            const len = 14 + R() * 46, t1 = t + len, j = () => (R() - .5) * 0.9;
            const px = cx + n[0] * o, py = cy + n[1] * o;
            s += `M${(px + u[0] * t + j()).toFixed(1)} ${(py + u[1] * t + j()).toFixed(1)}L${(px + u[0] * t1 + j()).toFixed(1)} ${(py + u[1] * t1 + j()).toFixed(1)}`;
            t = t1 + R() * 3.5;
          }
        }
        out += `<path d="${s}" stroke="#1f1a16" stroke-width="${(w * (L ? .9 : 1)).toFixed(2)}" opacity="${(op * (L > 2 ? .85 : 1)).toFixed(2)}" fill="none" stroke-linecap="round"/>`;
      }
      return `<g clip-path="url(#${id})">${out}</g>`;
    },
    // strokes that follow a direction (hair, moustache, brows)
    strands(list, w = .8, op = .85, clip = null) {
      let s = list.map(p => p).join('');
      let g = `<path d="${s}" class="k" stroke-width="${w}" opacity="${op}"/>`;
      if (clip) { const id = `${P}c${uid++}`; B.defs.push(`<clipPath id="${id}"><path d="${clip}"/></clipPath>`); g = `<g clip-path="url(#${id})">${g}</g>`; }
      return g;
    },
  };
  return B;
}

// ---------------------------------------------------------------- geometry (500 x 500 figure space)
const G = {
  coatL: 'M226 350 C190 360 150 372 124 394 C98 418 90 462 86 510 L252 510 L252 420 Z',
  coatR: 'M274 350 C310 360 350 372 376 394 C402 418 410 462 414 510 L248 510 L248 420 Z',
  vest: 'M210 364 L250 440 L290 364 L298 510 L202 510 Z',
  vestR: 'M250 440 L290 364 L298 510 L250 510 Z',
  shirt: 'M226 350 L250 440 L274 350 Z',
  lapL: 'M226 350 L244 378 L236 396 L222 398 L246 508 L232 508 L194 412 L200 372 Z',
  lapR: 'M274 350 L256 378 L264 396 L278 398 L254 508 L268 508 L306 412 L300 372 Z',
  pocket: 'M324 430 L360 420 L356 404 L346 414 L338 402 L330 414 Z',
  neck: 'M230 306 L229 354 Q250 364 271 354 L270 306 Z',
  neckSh: 'M229 314 L271 314 L271 344 Q250 352 229 344 Z',
  colL: 'M228 340 L250 364 L236 372 L218 352 Z', colR: 'M272 340 L250 364 L264 372 L282 352 Z',
  bow: 'M250 364 L222 352 C216 360 216 372 222 378 Z M250 364 L278 352 C284 360 284 372 278 378 Z',
  arm: 'M104 420 C88 462 92 500 112 512 L206 486 L200 450 L146 464 C140 446 140 424 146 404 Z',
  cuff: 'M196 446 L214 442 L220 488 L202 492 Z',
  glove: 'M214 444 C228 434 246 436 252 446 C256 454 250 462 240 462 C250 468 246 478 236 478 L218 482 Z',
  saucer: ell(214, 440, 50, 10),
  cup: 'M190 404 C190 422 196 436 214 438 C232 436 238 422 238 404 Z',
  cupSh: 'M222 406 L238 404 C238 420 232 434 216 438 C228 428 228 416 222 406 Z',
  face: 'M250 128 C210 128 186 158 185 208 C185 240 190 268 202 290 C214 310 230 326 250 330 C270 326 286 310 298 290 C310 268 315 240 315 208 C314 158 290 128 250 128 Z',
  earL: 'M187 206 C175 198 168 222 172 238 C175 250 184 256 192 250 Z',
  hair: 'M186 214 C178 186 180 156 196 136 C212 116 236 106 262 108 C290 110 312 124 322 150 C328 168 324 192 316 214 C312 190 304 172 290 162 C272 152 246 150 226 154 C206 160 192 182 186 214 Z',
  faceSh: 'M298 166 C314 196 316 240 304 278 C294 302 276 320 252 331 C278 306 294 272 298 232 C300 206 300 186 298 166 Z',
  nose: 'M253 232 C257 246 263 258 265 266 L258 271 C256 256 254 244 251 232 Z',
  stache: 'M250 279 C243 271 229 268 217 272 C207 276 200 275 196 269 C194 266 194 262 196 259 C197 266 201 274 210 279 C220 285 236 290 244 289 C248 288 250 286 250 284 Z ' + mirror('M250 279 C243 271 229 268 217 272 C207 276 200 275 196 269 C194 266 194 262 196 259 C197 266 201 274 210 279 C220 285 236 290 244 289 C248 288 250 286 250 284 Z'),
};
G.earR = mirror(G.earL);
const HL = [[186, 214], [192, 182], [206, 160], [226, 154], [246, 150], [272, 152], [290, 162], [304, 172], [312, 190], [316, 214]];
function onHL(s) { const k = s * (HL.length - 1), j = Math.min(HL.length - 2, Math.floor(k)), f = k - j; return [HL[j][0] * (1 - f) + HL[j + 1][0] * f, HL[j][1] * (1 - f) + HL[j + 1][1] * f]; }

const MOUTHS = `
  <g class="mouth m0"><path class="k" stroke-width="1.6" d="M237 297 C243 299 257 299 263 297"/><path class="k" stroke-width=".8" opacity=".55" d="M243 306 Q250 309 257 306"/></g>
  <g class="mouth m1"><path fill="#2a211c" d="M238 295 Q250 292 262 295 Q250 304 238 295Z"/><path class="k" stroke-width=".8" opacity=".55" d="M243 308 Q250 311 257 308"/></g>
  <g class="mouth m2"><path fill="#2a211c" d="M236 294 Q250 290 264 294 Q261 310 250 310 Q239 310 236 294Z"/><path fill="#b9675a" opacity=".8" d="M243 305 Q250 301 257 305 Q250 309 243 305Z"/></g>
  <g class="mouth m3"><path fill="#2a211c" d="M234 293 Q250 288 266 293 Q263 318 250 318 Q237 318 234 293Z"/><path fill="#b9675a" opacity=".8" d="M241 311 Q250 305 259 311 Q250 316 241 311Z"/><path fill="#f4ecdb" d="M240 294 Q250 292 260 294 L259 297 Q250 296 241 297Z"/></g>
  <g class="mouth msmile"><path class="k" stroke-width="1.7" d="M234 294 C240 303 260 303 266 294"/><path class="k" stroke-width=".8" opacity=".5" d="M231 291 L234 294 M269 291 L266 294"/></g>`;

function eyeMarkup(B, sx) {     // sx = +1 left eye (cx 223), -1 right eye (mirrored, cx 277)
  const X = x => sx > 0 ? x : 500 - x, cx = X(223), ix = sx > 0 ? 224 : 278;
  const pts = s => s.replace(/(-?\d+\.?\d*)\s+(-?\d+\.?\d*)/g, (m, x, y) => `${X(+x).toFixed(1)} ${y}`);
  const almond = pts('M210 222 C214 214 230 212 237 220 C232 229 216 230 210 222 Z');
  const id = `eyeclip${sx > 0 ? 'L' : 'R'}`;
  B.defs.push(`<clipPath id="${B.P}${id}"><path d="${almond}"/></clipPath>`);
  let iris = '';
  for (let i = 0; i < 14; i++) { const a = i / 14 * Math.PI * 2; iris += `M${(ix + Math.cos(a) * 2.6).toFixed(1)} ${(223 + Math.sin(a) * 2.6).toFixed(1)}L${(ix + Math.cos(a) * 5.4).toFixed(1)} ${(223 + Math.sin(a) * 5.4).toFixed(1)}`; }
  return `
  <g class="eye-open">
    <path d="${almond}" fill="#fbf6ea"/>
    <g clip-path="url(#${B.P}${id})"><g class="pupils">
      <circle class="iris-c" cx="${ix}" cy="223" r="5.8" fill="#6f7f86" opacity=".55"/>
      <path d="${iris}" class="k" stroke-width=".55" opacity=".8"/>
      <circle cx="${ix}" cy="223" r="5.8" class="k" stroke-width="1"/>
      <circle cx="${ix}" cy="223" r="2.5" fill="#1f1a16"/>
      <circle cx="${ix + 1.8}" cy="221" r="1.2" fill="#fbf6ea"/>
    </g>
    <path d="${pts('M210 218 C216 214 230 213 237 218 L237 222 C230 218 216 219 210 222 Z')}" fill="#1f1a16" opacity=".18"/></g>
    ${B.k(pts('M209.5 222.5 C214 214 230 212 237.5 220'), 2.2)}
    ${B.k(pts('M211 216 C217 209 231 208 239 214'), .9, 'opacity=".6"')}
    ${B.k(pts('M212 226 C219 231 230 231 236 226'), .8, 'opacity=".55"')}
    ${B.k(pts('M213 234 C220 238 230 238 236 234'), .7, 'opacity=".4"')}
  </g>
  <g class="eye-closed">
    ${B.k(pts('M209.5 222 C216 229.5 230 229.5 237.5 222'), 2.2)}
    ${B.k(pts('M213 226 L211 229 M218 228 L217 231.5 M224 228.6 L224 232 M230 228 L231 231.5'), .8)}
    ${B.k(pts('M211 216 C217 209 231 208 239 214'), .9, 'opacity=".6"')}
  </g>`;
}

function browMarkup(B, R, sx) {
  const X = x => sx > 0 ? x : 500 - x;
  const list = [];
  for (let i = 0; i < 34; i++) {
    const u = i / 33, x = 200 + 42 * u, y = 195 - 10 * Math.sin(Math.PI * (0.15 + u * .75)) - 2 * u;
    const dx = 5 + R() * 3, dy = -2.5 - R() * 2;
    list.push(`M${X(x + (R() - .5)).toFixed(1)} ${(y + 2.5).toFixed(1)}L${X(x + dx * (u < .3 ? -.6 : 1)).toFixed(1)} ${(y + dy).toFixed(1)}`);
  }
  return `<g class="ibrow ${sx > 0 ? 'l' : 'r'}">${B.strands(list, 1.2, .9)}${B.k(`M${X(200)} 195 C${X(212)} 184 ${X(230)} 183 ${X(243)} 189`, 1.1, 'opacity=".5"')}</g>`;
}

function figure(P, opts) {
  const R = rng(20261224), B = Builder(P, R); B.P = P;
  const k = B.k, H = B.hatch;

  // hair strands: swept back from the hairline toward the crown
  const hs = [];
  for (let i = 0; i < 150; i++) {
    const s = R(), p0 = onHL(s), dx = p0[0] - 250;
    const c = [250 + dx * 1.04 + (R() - .5) * 10, 110 + Math.abs(dx) * .5 + (R() - .5) * 8];
    const m = [(p0[0] + c[0]) / 2 + Math.sign(dx) * (4 + R() * 6), (p0[1] + c[1]) / 2 - 6 - R() * 6];
    const st = R() * .25, sx0 = p0[0] + (m[0] - p0[0]) * st, sy0 = p0[1] + (m[1] - p0[1]) * st + 2;
    hs.push(`M${sx0.toFixed(1)} ${sy0.toFixed(1)}Q${m[0].toFixed(1)} ${m[1].toFixed(1)} ${c[0].toFixed(1)} ${c[1].toFixed(1)}`);
  }
  const wisps = [];
  for (let i = 0; i < 7; i++) { const x = 205 + i * 15 + R() * 6, y = 112 + Math.abs(x - 255) * .35; wisps.push(`M${x} ${y + 4}Q${x + 8} ${y - 8} ${x + 16 + R() * 6} ${y - 3}`); }

  // moustache hairs
  const ms = [];
  for (let i = 0; i < 110; i++) {
    const sd = i % 2 ? -1 : 1, u = Math.pow(R(), .8), y0 = 278 + R() * 8;
    const x1 = 250 + sd * (8 + 50 * u), y1 = 282 + (R() - .5) * 8 - 16 * Math.pow(u, 3);
    ms.push(`M${(250 + sd * (1 + R() * 3)).toFixed(1)} ${y0.toFixed(1)}Q${(250 + sd * 22 * u).toFixed(1)} ${(y0 + 3).toFixed(1)} ${x1.toFixed(1)} ${y1.toFixed(1)}`);
  }
  const curl = 'M196 260 C196 253 203 251 205 255 C207 259 202 262 200 259';

  // ---- body
  const body = `
    ${B.fill(G.coatL, '#1f1a16', .42)}${B.fill(G.coatR, '#1f1a16', .5)}
    ${B.wash(G.coatL + G.coatR, '#3b4258', .35)}
    ${H(G.coatL, 4, 62, 4.4, .75)}${H(G.coatR, 5, 62, 4.1, .8)}
    ${k('M226 350 C190 360 150 372 124 394 C98 420 90 462 84 510', 2)}${k('M274 350 C310 360 350 372 376 394 C402 420 410 462 416 510', 2.2)}
    <path d="M150 390 C128 406 116 432 110 470 M352 390 C372 404 384 428 390 462" stroke="#f4ecdb" stroke-width="2.2" fill="none" opacity=".55"/>
    ${B.paper(G.vest)}${B.wash(G.vest, '#7d6850', .35)}${H(G.vest, 2, 48, 4.2, .7)}${H(G.vestR, 3, 48, 4, .7)}
    ${k('M210 364 L250 440 L290 364', 1.4)}${k('M250 440 L250 510', 1)}
    <circle cx="250" cy="462" r="3.6" fill="#c9962f"/><circle cx="250" cy="462" r="3.6" class="k" stroke-width=".9"/>
    <circle cx="250" cy="490" r="3.6" fill="#c9962f"/><circle cx="250" cy="490" r="3.6" class="k" stroke-width=".9"/>
    <path d="M254 470 Q272 486 290 472" stroke="#b5862c" stroke-width="2.2" fill="none" stroke-dasharray="2.6 2"/>
    ${B.paper(G.shirt)}${H('M250 440 L274 350 L262 356 L250 400 Z', 1, 80, 4, .5)}${k(G.shirt, 1.3)}
    <circle cx="250" cy="392" r="2.2" fill="#1f1a16"/><circle cx="250" cy="412" r="2.2" fill="#1f1a16"/>
    ${B.fill(G.lapL + G.lapR, '#1f1a16', .55)}${H(G.lapL, 3, -20, 3.6, .7)}${H(G.lapR, 4, -20, 3.4, .75)}
    ${k(G.lapL, 1.5)}${k(G.lapR, 1.6)}
    <path d="M201 376 L222 398 L244 504 M299 376 L278 398 L256 504" stroke="#f4ecdb" stroke-width="1.3" fill="none" opacity=".7"/>
    ${B.paper(G.pocket)}${B.wash(G.pocket, '#9c3a35', .55)}${H(G.pocket, 1, 30, 3.6, .5)}${k(G.pocket, 1.2)}
    ${B.paper(G.neck)}${B.wash(G.neck, '#e3bf9d', .45)}${H(G.neckSh, 3, 20, 3.8, .75)}${k('M230 306 L229 352 M270 306 L271 352', 1.3)}
    ${B.paper(G.colL)}${B.paper(G.colR)}${H(G.colR, 1, 70, 3.6, .55)}${k(G.colL, 1.3)}${k(G.colR, 1.3)}
    ${B.fill(G.bow, '#1f1a16', .72)}${H(G.bow, 3, 10, 2.8, .8)}${k(G.bow, 1.3)}
    <rect x="243.5" y="357.5" width="13" height="13" rx="4" fill="#1f1a16"/>
    <path d="M226 360 L240 364 M274 360 L260 364" stroke="#f4ecdb" stroke-width="1" opacity=".55"/>`;

  // ---- arm, glove, teacup
  const arm = `
    ${B.fill(G.arm, '#1f1a16', .45)}${B.wash(G.arm, '#3b4258', .35)}${H(G.arm, 4, 30, 4.2, .78)}${k(G.arm, 1.8)}
    <path d="M112 440 C104 470 106 492 116 504" stroke="#f4ecdb" stroke-width="1.8" fill="none" opacity=".5"/>
    ${B.paper(G.cuff)}${H('M196 470 L218 466 L220 488 L202 492 Z', 1, 80, 3.4, .5)}${k(G.cuff, 1.3)}
    ${B.paper(G.glove)}${B.wash('M228 452 L252 446 L250 462 L240 462 L246 474 L236 478 L222 480 Z', '#c8c2b6', .5)}
    ${H('M222 458 L252 452 L248 462 L240 464 L246 476 L236 480 L220 482 Z', 1, -30, 3.3, .55)}${k(G.glove, 1.4)}
    ${k('M222 458 L242 460 M222 470 L238 470 M226 448 C232 446 238 447 242 450', .8, 'opacity=".7"')}
    ${B.paper(G.saucer)}${H(ell(214, 444, 48, 6) + '', 2, 0, 3, .55)}${k(G.saucer, 1.4)}
    <path d="M172 442 Q214 452 256 442" stroke="#b5862c" stroke-width="1.6" fill="none"/>
    ${B.paper(G.cup)}${B.wash(G.cupSh, '#9aa3ad', .5)}${H(G.cupSh, 2, 80, 3, .6)}${k(G.cup, 1.4)}
    ${k('M238 410 C252 408 254 424 236 428', 1.4)}${k('M196 416 C200 426 206 432 212 434', .6, 'opacity=".5"')}
    <path d="${ell(214, 404, 24, 5)}" fill="#f4ecdb"/><path d="${ell(214, 404.6, 21.5, 3.8)}" fill="#8a5a2b" opacity=".85"/>
    ${H(ell(214, 404.6, 21.5, 3.8), 3, 0, 2.2, .6)}<path d="M200 403.5 Q208 402 214 403" stroke="#f4ecdb" stroke-width=".9" fill="none" opacity=".7"/>
    ${k(ell(214, 404, 24, 5), 1.3)}<path d="${ell(214, 404, 24, 5)}" stroke="#b5862c" stroke-width="1" fill="none" transform="translate(0 .8)"/>
    <g class="steam"><path d="M204 394 C196 382 212 372 204 360 C198 350 210 342 206 330"/><path d="M216 394 C224 380 208 370 216 356 C222 346 212 338 218 326"/><path d="M226 394 C220 384 232 376 226 366"/></g>`;

  // ---- head
  const head = `
    ${B.paper(G.earL)}${B.paper(G.earR)}${B.wash(G.earL + G.earR, '#dba98a', .55)}
    ${H(G.earR, 2, 60, 3.4, .6)}${k(G.earL, 1.4)}${k(G.earR, 1.5)}
    ${k('M181 214 C177 224 179 238 186 244 M319 214 C323 224 321 238 314 244', .9, 'opacity=".75"')}
    ${B.paper(G.face)}${B.wash(G.face, '#e6c19f', .5)}
    ${B.wash(ell(212, 262, 13, 9) + ell(288, 262, 13, 9), '#d48e7c', .22)}${B.wash(ell(262, 266, 6, 5), '#d48e7c', .3)}
    ${H(G.faceSh, 2, 58, 3.8, .65)}${H(G.nose, 2, 70, 3, .65)}
    ${H(ell(286, 212, 17, 7), 2, 40, 3.6, .5)}${H(ell(228, 210, 14, 5), 1, 40, 3.8, .45)}
    ${H('M232 274 C240 270 260 270 268 274 L268 286 L232 286 Z', 1, 20, 3.4, .5)}
    ${H('M244 316 C248 322 256 322 262 316 C262 324 256 330 250 330 C246 328 244 322 244 316 Z', 2, 50, 3.4, .5)}
    ${H('M190 186 C204 180 222 178 230 186 L230 192 C214 188 200 192 190 196 Z', 1, 50, 3.6, .4)}
    ${k('M250 128 C210 128 186 158 185 208 C185 240 190 268 202 290 C214 310 230 326 250 330', 1.5)}
    ${k('M250 330 C270 326 286 310 298 290 C310 268 315 240 315 208 C314 168 300 140 278 132', 1.9)}
    <path d="${G.hair}" fill="#f4ecdb"/>${B.wash(G.hair, '#aab0bb', .5)}
    ${B.strands(hs, .75, .8, G.hair)}
    ${H('M300 128 C322 146 330 180 316 214 C312 190 304 172 290 162 C298 152 302 140 300 128 Z', 3, -50, 3.6, .6)}
    ${H('M186 214 C192 182 206 160 226 154 C246 150 272 152 290 162 C304 172 312 190 316 214 C306 196 296 180 280 172 C262 164 236 164 220 170 C204 178 192 194 186 214 Z', 1, -40, 3.6, .45)}
    ${k(G.hair, 1.5)}${B.strands(wisps, .7, .6)}
    ${k('M226 172 Q250 166 274 172 M232 181 Q250 177 268 181', .8, 'opacity=".55"')}
    ${k('M199 226 L191 224 M199 232 L192 236 M301 226 L309 224 M301 232 L308 236', .8, 'opacity=".65"')}
    ${k('M232 268 C226 280 226 292 230 302 M268 268 C274 280 274 292 270 302', 1, 'opacity=".7"')}
    ${browMarkup(B, R, 1)}${browMarkup(B, R, -1)}
    ${eyeMarkup(B, 1)}${eyeMarkup(B, -1)}
    ${k('M247 232 C246 244 245 254 243 262', .8, 'opacity=".45"')}
    ${k('M254 230 C256 244 262 256 264 264 C266 270 260 274 254 272', 1.4)}
    ${k('M240 266 C236 268 236 273 242 273 C246 273 248 271 250 272 M260 271 C263 271 264 268 262 266', 1.1)}
    ${MOUTHS}
    ${k('M244 321 Q250 324 256 321', .8, 'opacity=".55"')}
    <g class="stache">
      ${B.fill(G.stache, '#2c2826', .68)}${B.wash(G.stache, '#9a9ea6', .45)}
      ${B.strands(ms, .75, .9, G.stache)}${k(G.stache, .9, 'opacity=".85"')}
      ${k(curl, 1.5)}${k(mirror(curl), 1.5)}
      ${k('M247 279 L245 287 M253 279 L255 287', .7, 'opacity=".6"')}
      <path d="M244 276 C234 272 222 272 212 277 C206 279 202 276 199 271 M256 276 C266 272 278 272 288 277 C294 279 298 276 301 271" stroke="#fbf6ea" stroke-width=".8" fill="none" opacity=".35"/>
    </g>
    <!-- glasses --><g class="specs">
    <circle cx="223" cy="223" r="24" fill="#fbf6ea" opacity=".14"/><circle cx="277" cy="223" r="24" fill="#fbf6ea" opacity=".14"/>
    <clipPath id="${P}lensL"><circle cx="223" cy="223" r="23"/></clipPath><clipPath id="${P}lensR"><circle cx="277" cy="223" r="23"/></clipPath>
    <g clip-path="url(#${P}lensL)"><path class="lglint" d="M213 248 L231 196 M221 250 L237 204" stroke="#fffaf0" stroke-width="2.4"/></g>
    <g clip-path="url(#${P}lensR)"><path class="lglint" d="M267 248 L285 196 M275 250 L291 204" stroke="#fffaf0" stroke-width="2.4"/>${H(ell(286, 234, 14, 10), 1, 30, 3.4, .25)}</g>
    <g stroke="#c9962f" stroke-width="2.8" fill="none"><circle cx="223" cy="223" r="24"/><circle cx="277" cy="223" r="24"/><path d="M247 219 Q250 213 253 219 M199 219 L186 214 M301 219 L314 214"/></g>
    ${k(ell(223, 223, 24, 24), 1.1)}${k(ell(277, 223, 24, 24), 1.2)}${k('M247 219 Q250 213 253 219 M199 219 L186 214 M301 219 L314 214', 1.1)}
    ${k('M206 210 C210 204 216 201 222 200', 1, 'stroke="#fbf6ea" opacity=".8"')}</g>`;

  const fade = opts.sheet ? `mask="url(#${P}fade)"` : '';
  const inner = `
  <g class="figure"><g class="breath">
    <g ${fade}>${body}</g>
    <g class="cupArm" ${fade}>${arm}</g>
    <g class="head">${head}</g>
    <g class="fx listen">${k('M150 202 Q138 216 150 230 M136 192 Q116 216 136 240', 1.8)}</g>
    <g class="fx think"><circle class="dot" cx="338" cy="142" r="4.5" fill="#1f1a16"/><circle class="dot" cx="356" cy="126" r="5.5" fill="#1f1a16"/><circle class="dot" cx="376" cy="108" r="6.5" fill="#1f1a16"/></g>
  </g></g>`;
  return { inner, B, eyes: () => `${browMarkup(B, rng(5), 1)}${eyeMarkup(B, 1)}` };
}

const DEFS = (P, boil) => `
  <filter id="${P}wash" x="-10%" y="-10%" width="120%" height="120%"><feTurbulence type="fractalNoise" baseFrequency="0.04" numOctaves="2" seed="9"/><feDisplacementMap in="SourceGraphic" scale="5" xChannelSelector="R" yChannelSelector="G"/><feGaussianBlur stdDeviation=".9"/></filter>
  <filter id="${P}grain" x="0" y="0" width="100%" height="100%"><feTurbulence type="fractalNoise" baseFrequency="0.85" numOctaves="3" seed="4"/><feColorMatrix values="0 0 0 0 0.42  0 0 0 0 0.34  0 0 0 0 0.24  0 0 0 0.16 0"/></filter>
  <filter id="${P}blot" x="-20%" y="-20%" width="140%" height="140%"><feTurbulence type="fractalNoise" baseFrequency="0.02" numOctaves="3" seed="2"/><feDisplacementMap in="SourceGraphic" scale="14"/><feGaussianBlur stdDeviation="2.4"/></filter>
  ${boil ? `<filter id="${P}boil" x="-3%" y="-3%" width="106%" height="106%"><feTurbulence class="boilT" type="fractalNoise" baseFrequency="0.03" numOctaves="2" seed="1"/><feDisplacementMap in="SourceGraphic" scale="1.8" xChannelSelector="R" yChannelSelector="G"/></filter>` : ''}
  <radialGradient id="${P}age" cx="50%" cy="45%" r="70%"><stop offset="60%" stop-color="#8a6a3a" stop-opacity="0"/><stop offset="100%" stop-color="#8a6a3a" stop-opacity=".28"/></radialGradient>
  <linearGradient id="${P}fadeG" x1="0" y1="0" x2="0" y2="1" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#fff"/></linearGradient>`;

// ghost lines: a second, lighter pass a hair off the first, like an artist's searching stroke
function addGhosts(svg, seed) {
  const R = rng(seed);
  svg.querySelectorAll('.figure path.k').forEach(p => {
    if (R() > .55 || +p.getAttribute('stroke-width') < 1) return;
    const g = p.cloneNode(); g.classList.add('ghost');
    g.setAttribute('stroke-width', (+p.getAttribute('stroke-width') * .45).toFixed(2));
    g.setAttribute('transform', `translate(${((R() - .5) * 2.4).toFixed(2)} ${((R() - .5) * 2.4).toFixed(2)})`);
    p.after(g);
  });
}


/* ---------------------------------------------------------------- mount into the app
   The portrait sits in a circle (radius 190 around 250,260 in drawing units); the
   viewBox leaves room around it for the halo ticks app.js draws on #halo. */
function mountButler() {
  const host = document.getElementById('avatar'); if (!host) return;
  const f = figure('B', { sheet: false });
  host.setAttribute('viewBox', '-66.5 -56.5 633 633');
  host.innerHTML = `<defs>${DEFS('B', true)}${f.B.defs.join('')}
      <clipPath id="Bport"><circle cx="250" cy="260" r="190"/></clipPath></defs>
    <circle cx="250" cy="260" r="190" fill="#f6eedd"/>
    <g clip-path="url(#Bport)">
      <path d="${ell(262, 236, 150, 150)}" fill="#d9c9a6" opacity=".4" filter="url(#Bblot)"/>
      <g id="bust" data-pose="chest" data-mouth="0" filter="url(#Bboil)">${f.inner}</g>
      <rect x="60" y="70" width="380" height="380" filter="url(#Bgrain)" style="mix-blend-mode:multiply"/>
    </g>
    <g class="portrait-frame" fill="none" stroke="#231c17" stroke-linecap="round" filter="url(#inkRough)">
      <circle cx="250" cy="260" r="191" stroke-width="2.2"/><circle cx="251" cy="259" r="196" stroke-width=".9" opacity=".5"/>
      <circle cx="250" cy="260" r="183" stroke-width=".7" stroke-dasharray="2 6" opacity=".55"/>
      <path d="M250 62 L256 70 L250 78 L244 70 Z M250 442 L256 450 L250 458 L244 450 Z" fill="#f3ead6" stroke-width="1.3"/>
    </g>
    <circle cx="250" cy="260" r="187.5" fill="none" stroke="#b5862c" stroke-width="1.6"/>`;
  addGhosts(host, 77);
  // hand-drawn "boil": swap the displacement seed a few times a second (paused while hidden or gaming)
  const t = host.querySelector('.boilT'); let b = 0;
  setInterval(() => { if (document.hidden || document.body.classList.contains('gaming')) return; b = (b + 1) % 3; t.setAttribute('seed', 1 + b * 7); }, 170);
}
mountButler();
