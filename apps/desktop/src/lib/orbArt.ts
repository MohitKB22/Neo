/**
 * Neo's orb, drawn on a 2D canvas: a glass bubble with a glowing inner sphere,
 * a ribbon of waves through it, four orbits with travelling nodes and dust,
 * two thin outer circles with a crosshair, and wave bars that move with the voice.
 *
 * It is a pure drawing function so the same code runs in the app and in
 * previews. Colours come from the theme; nothing here is hard-coded blue.
 *
 * States:
 * - idle: slow drift and a gentle breath.
 * - listening: ripples flow inward to the sphere; waves and bars follow your voice.
 * - speaking: rings ripple outward; waves, bars and dust pulse with Neo's voice.
 * - thinking: orbits and arcs spin up and a scan sweeps the rings.
 * - muted / offline: dimmed (offline in grey).
 */

export type OrbState = 'idle' | 'listening' | 'thinking' | 'speaking' | 'muted' | 'offline';

export type RGB = readonly [number, number, number];

export interface OrbColors {
  /** Orbit, wave and ring strokes. */
  line: RGB;
  /** Glows and halos. */
  glow: RGB;
  /** The hottest highlights. */
  core: RGB;
  mid: RGB;
  deep: RGB;
  ink: RGB;
}

/** The theme's channels as "r,g,b" strings (see theme.ts). */
export interface ThemeChannels {
  accent: string;
  hi: string;
  pale: string;
  strong: string;
  deep: string;
  ink: string;
}

const GREY: OrbColors = {
  line: [170, 178, 190],
  glow: [110, 118, 130],
  core: [215, 220, 228],
  mid: [130, 138, 150],
  deep: [40, 44, 52],
  ink: [10, 11, 14],
};

function parse(channels: string): RGB {
  const [r = 0, g = 0, b = 0] = channels.split(/[\s,]+/).map(Number);
  return [r, g, b];
}

function mix(a: RGB, b: RGB, amount: number): RGB {
  return [
    Math.round(a[0] + (b[0] - a[0]) * amount),
    Math.round(a[1] + (b[1] - a[1]) * amount),
    Math.round(a[2] + (b[2] - a[2]) * amount),
  ];
}

/** Orb colours from the current theme: lines sit between its highlight and pale tones. */
export function colorsFromTheme(theme: ThemeChannels): OrbColors {
  const accent = parse(theme.accent);
  const hi = parse(theme.hi);
  const pale = parse(theme.pale);
  return {
    line: mix(hi, pale, 0.4),
    glow: accent,
    core: pale,
    mid: mix(accent, hi, 0.5),
    deep: parse(theme.deep),
    ink: parse(theme.ink),
  };
}

const rgba = (c: RGB, a: number) =>
  `rgba(${c[0]},${c[1]},${c[2]},${Math.max(0, Math.min(1, a)).toFixed(3)})`;

function seeded(seed: number) {
  let s = seed;
  return () => (s = (s * 16807) % 2147483647) / 2147483647;
}

interface Orbit {
  tilt: number;
  rx: number;
  ry: number;
  speed: number;
  nodes: number[];
}

/** The four orbits, after the reference: one wide, two crossed, one tilted. */
const ORBITS: Orbit[] = [
  { tilt: -0.06, rx: 1.42, ry: 0.38, speed: 0.11, nodes: [0.08, 0.58] },
  { tilt: 0.82, rx: 1.46, ry: 0.34, speed: -0.09, nodes: [0.3, 0.8] },
  { tilt: -0.82, rx: 1.46, ry: 0.34, speed: 0.08, nodes: [0.7] },
  { tilt: 0.22, rx: 1.36, ry: 0.5, speed: -0.07, nodes: [0.45, 0.95] },
];

/** Two thin outer circles. */
const RINGS = [1.5, 2.0];

interface Dust {
  orbit: number;
  angle: number;
  offset: number;
  size: number;
  phase: number;
  speed: number;
}

const DUST: Dust[] = (() => {
  const random = seeded(29);
  const dust: Dust[] = [];
  ORBITS.forEach((_, orbit) => {
    // Dust gathers on two stretches of each orbit, like a comet's trail.
    const clusters = [random() * Math.PI * 2, random() * Math.PI * 2];
    for (let i = 0; i < 46; i++) {
      const centre = clusters[i % 2]!;
      const spread = (random() + random() + random() - 1.5) * 1.1;
      dust.push({
        orbit,
        angle: centre + spread,
        offset: (random() - 0.5) * 0.09,
        size: 0.4 + random() * 1.3,
        phase: random() * Math.PI * 2,
        speed: 0.6 + random() * 0.8,
      });
    }
  });
  return dust;
})();

const STARS = (() => {
  const random = seeded(7);
  return Array.from({ length: 60 }, () => ({
    angle: random() * Math.PI * 2,
    radius: 0.62 + random() * 0.34,
    size: 0.4 + random() * 1.1,
    phase: random() * Math.PI * 2,
  }));
})();

const INNER_DUST = (() => {
  const random = seeded(41);
  return Array.from({ length: 150 }, () => ({
    angle: random() * Math.PI * 2,
    radius: 0.35 + 0.65 * Math.sqrt(random()),
    size: 0.3 + random() * 0.9,
    phase: random() * Math.PI * 2,
  }));
})();

const BARS = (() => {
  const random = seeded(19);
  return Array.from({ length: 34 }, () => 0.25 + random() * 0.75);
})();

const ENERGY: Record<OrbState, number> = {
  idle: 0.3,
  listening: 0.45,
  thinking: 0.6,
  speaking: 0.5,
  muted: 0.12,
  offline: 0.05,
};
const SPIN: Record<OrbState, number> = {
  idle: 1,
  listening: 1.4,
  thinking: 5,
  speaking: 1.8,
  muted: 0.4,
  offline: 0.2,
};

export interface DrawOptions {
  state: OrbState;
  /** Voice level, 0..1, already smoothed. Used while listening or speaking. */
  level?: number;
  colors: OrbColors;
  /** A soft dot used for dust and stars (see makeSprite); drawn as arcs if absent. */
  sprite?: CanvasImageSource | null;
}

/** A small soft dot, drawn once and stamped for every particle (cheaper than blur). */
export function makeSprite(colors: OrbColors): HTMLCanvasElement | null {
  if (typeof document === 'undefined') return null;
  const sprite = document.createElement('canvas');
  sprite.width = sprite.height = 32;
  const g = sprite.getContext('2d');
  if (!g) return null;
  const gradient = g.createRadialGradient(16, 16, 0, 16, 16, 16);
  gradient.addColorStop(0, rgba(colors.core, 1));
  gradient.addColorStop(0.3, rgba(colors.line, 0.6));
  gradient.addColorStop(1, rgba(colors.glow, 0));
  g.fillStyle = gradient;
  g.fillRect(0, 0, 32, 32);
  return sprite;
}

/** How big the sphere is for a canvas of this size; the figure reaches 2 R. */
export function orbRadius(width: number, height: number): number {
  return Math.min(width / 4.7, height / 4.3);
}

export function drawOrb(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  t: number,
  options: DrawOptions,
): void {
  const { state, sprite } = options;
  const C = state === 'offline' ? GREY : options.colors;
  const voice = state === 'listening' || state === 'speaking';
  const level = voice ? Math.max(0, Math.min(1, options.level ?? 0)) : 0;
  const energy = Math.min(1, ENERGY[state] + level * 0.6);
  const spin = SPIN[state];
  const dim = state === 'offline' ? 0.5 : state === 'muted' ? 0.65 : 1;
  const cx = width / 2;
  const cy = height / 2;
  const breathe = state === 'idle' ? Math.sin(t * 1.3) * 0.012 : 0;
  const R = orbRadius(width, height) * (1 + breathe + level * 0.035);

  ctx.clearRect(0, 0, width, height);
  ctx.save();
  ctx.globalAlpha = dim;
  ctx.lineCap = 'round';

  const dot = (x: number, y: number, size: number, alpha: number) => {
    if (alpha <= 0.01) return;
    if (sprite) {
      ctx.globalAlpha = dim * Math.min(1, alpha);
      ctx.drawImage(sprite, x - size, y - size, size * 2, size * 2);
      ctx.globalAlpha = dim;
    } else {
      ctx.fillStyle = rgba(C.line, alpha);
      ctx.beginPath();
      ctx.arc(x, y, size * 0.4, 0, Math.PI * 2);
      ctx.fill();
    }
  };

  // -- bloom behind everything
  let g = ctx.createRadialGradient(cx, cy, R * 0.2, cx, cy, R * 2.3);
  g.addColorStop(0, rgba(C.glow, 0.2 + energy * 0.14));
  g.addColorStop(0.45, rgba(C.deep, 0.14));
  g.addColorStop(1, rgba(C.ink, 0));
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, width, height);

  // -- outer rings, crosshair, ruler ticks
  ctx.save();
  ctx.translate(cx, cy);
  RINGS.forEach((ring, index) => {
    ctx.strokeStyle = rgba(C.line, 0.2 - index * 0.04);
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(0, 0, ring * R, 0, Math.PI * 2);
    ctx.stroke();
  });
  ctx.strokeStyle = rgba(C.line, 0.13);
  ctx.beginPath();
  for (let k = 0; k < 4; k++) {
    const a = (k * Math.PI) / 2;
    ctx.moveTo(Math.cos(a) * R * 1.12, Math.sin(a) * R * 1.12);
    ctx.lineTo(Math.cos(a) * R * 2.07, Math.sin(a) * R * 2.07);
  }
  ctx.stroke();
  ctx.strokeStyle = rgba(C.line, 0.07);
  ctx.beginPath();
  for (let k = 0; k < 4; k++) {
    const a = Math.PI / 4 + (k * Math.PI) / 2;
    ctx.moveTo(Math.cos(a) * R * 1.52, Math.sin(a) * R * 1.52);
    ctx.lineTo(Math.cos(a) * R * 2.03, Math.sin(a) * R * 2.03);
  }
  ctx.stroke();
  for (const centre of [-Math.PI / 2, Math.PI / 2]) {
    for (let i = -18; i <= 18; i++) {
      const a = centre + i * 0.026;
      const long = i % 5 === 0;
      const r0 = R * 2.0;
      const r1 = r0 - R * (long ? 0.075 : 0.038);
      ctx.strokeStyle = rgba(C.line, long ? 0.34 : 0.2);
      ctx.beginPath();
      ctx.moveTo(Math.cos(a) * r0, Math.sin(a) * r0);
      ctx.lineTo(Math.cos(a) * r1, Math.sin(a) * r1);
      ctx.stroke();
    }
  }

  // thick arc segments that turn slowly (fast while thinking)
  const arcs: [number, number, number, number][] = [
    [1.5, 3.55, 0.55, 0.05],
    [2.0, 2.15, 0.42, -0.035],
    [1.5, 5.55, 0.36, 0.07],
    [2.0, 0.6, 0.3, -0.025],
  ];
  for (const [ring, start, length, rate] of arcs) {
    const a = start + t * rate * spin;
    ctx.strokeStyle = rgba(C.line, 0.38 + energy * 0.2);
    ctx.lineWidth = Math.max(2, R * 0.016);
    ctx.beginPath();
    ctx.arc(0, 0, ring * R, a, a + length);
    ctx.stroke();
  }
  ctx.lineWidth = 1;

  // nodes riding the rings
  const ringNodes: [number, number, number][] = [
    [1.5, -1.6, 0.02],
    [1.5, -0.7, 0.02],
    [2.0, 0.85, -0.015],
    [1.5, 1.66, 0.03],
    [2.0, 2.45, -0.01],
    [2.0, -2.28, -0.01],
  ];
  for (const [ring, start, rate] of ringNodes) {
    const a = start + t * rate * spin;
    ctx.fillStyle = rgba(C.line, 0.75);
    ctx.beginPath();
    ctx.arc(
      Math.cos(a) * ring * R,
      Math.sin(a) * ring * R,
      Math.max(1.6, R * 0.02),
      0,
      Math.PI * 2,
    );
    ctx.fill();
  }

  // a scan sweeping the rings while thinking
  if (state === 'thinking') {
    const a = t * 2.4;
    const sweep = ctx.createConicGradient ? ctx.createConicGradient(a - 0.6, 0, 0) : null;
    if (sweep) {
      sweep.addColorStop(0, rgba(C.glow, 0));
      sweep.addColorStop(0.1, rgba(C.glow, 0.14));
      sweep.addColorStop(0.104, rgba(C.line, 0.3));
      sweep.addColorStop(0.11, rgba(C.glow, 0));
      sweep.addColorStop(1, rgba(C.glow, 0));
      ctx.fillStyle = sweep;
      ctx.beginPath();
      ctx.arc(0, 0, R * 2.0, 0, Math.PI * 2);
      ctx.arc(0, 0, R * 1.1, 0, Math.PI * 2, true);
      ctx.fill();
    }
  }

  // -- voice: ripples in while listening, out while speaking
  if (voice) {
    for (let k = 0; k < 4; k++) {
      const phase = (t * (state === 'speaking' ? 0.55 : 0.45) + k / 4) % 1;
      const p = state === 'speaking' ? phase : 1 - phase;
      const radius = R * (1.04 + p * 0.98);
      const fade = state === 'speaking' ? 1 - phase : phase;
      ctx.strokeStyle = rgba(C.line, fade * (0.16 + level * 0.5));
      ctx.lineWidth = Math.max(1, R * (0.006 + level * 0.014));
      ctx.beginPath();
      ctx.arc(0, 0, radius, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.lineWidth = 1;
  }

  // -- wave bars: a row above, a row below, a stack on the right
  const barAlpha = 0.24 + energy * 0.3;
  const barWave = (i: number) => {
    const wobble = 0.5 + 0.5 * Math.sin(t * (1.6 + energy * 5) + i * 0.9);
    return BARS[i % BARS.length]! * (0.3 + energy * 0.9) * (0.45 + 0.55 * wobble);
  };
  ctx.strokeStyle = rgba(C.line, barAlpha);
  ctx.lineWidth = Math.max(1, R * 0.011);
  ctx.beginPath();
  for (const side of [-1, 1]) {
    const y = side * R * 1.61;
    for (let i = 0; i < 30; i++) {
      const x = -R * 0.04 + i * R * 0.026;
      const h = R * 0.1 * barWave(i + (side > 0 ? 7 : 0));
      ctx.moveTo(x, y - h);
      ctx.lineTo(x, y + h);
    }
  }
  for (let i = 0; i < 14; i++) {
    const y = -R * 0.34 + i * R * 0.052;
    const w = R * 0.11 * barWave(i + 13);
    ctx.moveTo(R * 1.61 - w, y);
    ctx.lineTo(R * 1.61 + w, y);
  }
  ctx.stroke();
  ctx.lineWidth = 1;
  ctx.restore();

  // -- orbits: back halves, then the bubble, then front halves
  const sway = Math.sin(t * 0.3) * 0.03;
  const orbitTilt = (orbit: Orbit, index: number) =>
    orbit.tilt +
    sway * (index % 2 ? -1 : 1) +
    (state === 'thinking' ? t * 0.08 * (index % 2 ? -1 : 1) : 0);
  const nodeSpeed = 0.5 + spin * 0.5;

  const drawOrbit = (orbit: Orbit, index: number, front: boolean) => {
    const tilt = orbitTilt(orbit, index);
    const rx = R * orbit.rx;
    const ry = R * orbit.ry;
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(tilt);
    ctx.strokeStyle = rgba(C.line, front ? 0.92 : 0.26);
    ctx.lineWidth = front ? Math.max(1.4, R * 0.011) : Math.max(1, R * 0.007);
    if (front) {
      ctx.shadowColor = rgba(C.glow, 0.95);
      ctx.shadowBlur = R * 0.06;
    }
    ctx.beginPath();
    ctx.ellipse(0, 0, rx, ry, 0, front ? 0 : Math.PI, front ? Math.PI : Math.PI * 2);
    ctx.stroke();
    ctx.shadowBlur = 0;

    // dust along the orbit, brighter on the near side
    for (const d of DUST) {
      if (d.orbit !== index) continue;
      const a = d.angle + t * orbit.speed * nodeSpeed * d.speed;
      const near = Math.sin(a) > 0;
      if (near !== front) continue;
      const k = 1 + d.offset;
      const twinkle = 0.55 + 0.45 * Math.sin(t * 3 + d.phase);
      const pulse = state === 'speaking' ? 0.6 + level * 1.2 : 1;
      dot(
        Math.cos(a) * rx * k,
        Math.sin(a) * ry * k,
        d.size * R * 0.026 * (front ? 1 : 0.7),
        (front ? 0.95 : 0.35) * twinkle * pulse,
      );
    }
    // the travelling nodes
    for (const n of orbit.nodes) {
      const a = (n + t * orbit.speed * 0.16 * nodeSpeed) * Math.PI * 2;
      if (Math.sin(a) > 0 !== front) continue;
      const x = Math.cos(a) * rx;
      const y = Math.sin(a) * ry;
      ctx.fillStyle = rgba(C.core, front ? 1 : 0.4);
      ctx.shadowColor = rgba(C.glow, 1);
      ctx.shadowBlur = front ? R * 0.08 : 0;
      ctx.beginPath();
      ctx.arc(x, y, R * (front ? 0.028 : 0.02), 0, Math.PI * 2);
      ctx.fill();
      ctx.shadowBlur = 0;
    }
    ctx.restore();
  };
  ORBITS.forEach((orbit, index) => drawOrbit(orbit, index, false));

  // -- the glass bubble
  ctx.save();
  ctx.translate(cx, cy);
  g = ctx.createRadialGradient(-R * 0.2, -R * 0.25, R * 0.1, 0, 0, R);
  g.addColorStop(0, rgba(C.deep, 0.1));
  g.addColorStop(0.74, rgba(C.deep, 0.17));
  g.addColorStop(0.94, rgba(C.mid, 0.22));
  g.addColorStop(1, rgba(C.core, 0.42));
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.arc(0, 0, R, 0, Math.PI * 2);
  ctx.fill();
  ctx.shadowColor = rgba(C.glow, 0.8);
  ctx.shadowBlur = R * 0.09;
  ctx.strokeStyle = rgba(C.core, 0.55 + energy * 0.2);
  ctx.lineWidth = Math.max(1.2, R * 0.008);
  ctx.beginPath();
  ctx.arc(0, 0, R, 0, Math.PI * 2);
  ctx.stroke();
  ctx.shadowBlur = 0;

  // stars between the inner sphere and the glass
  for (const s of STARS) {
    const twinkle = 0.3 + 0.7 * (0.5 + 0.5 * Math.sin(t * 1.4 + s.phase));
    const a = s.angle + t * 0.015;
    dot(Math.cos(a) * s.radius * R, Math.sin(a) * s.radius * R, s.size * R * 0.012, 0.5 * twinkle);
  }

  // -- the inner sphere
  const ri = R * (0.6 + level * 0.04);
  g = ctx.createRadialGradient(0, 0, ri * 0.3, 0, 0, ri * 1.35);
  g.addColorStop(0, rgba(C.glow, 0.32 + energy * 0.3));
  g.addColorStop(1, rgba(C.glow, 0));
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.arc(0, 0, ri * 1.35, 0, Math.PI * 2);
  ctx.fill();
  g = ctx.createRadialGradient(-ri * 0.25, -ri * 0.3, ri * 0.05, 0, 0, ri);
  g.addColorStop(0, rgba(C.mid, 0.55 + energy * 0.2));
  g.addColorStop(0.6, rgba(C.glow, 0.42));
  g.addColorStop(1, rgba(C.deep, 0.62));
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.arc(0, 0, ri, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = rgba(C.line, 0.5);
  ctx.lineWidth = Math.max(1, R * 0.006);
  ctx.stroke();
  const swirl = t * 0.05 * spin;
  for (const d of INNER_DUST) {
    const a = d.angle + swirl * (1.4 - d.radius);
    const twinkle = 0.4 + 0.6 * (0.5 + 0.5 * Math.sin(t * 2 + d.phase));
    dot(
      Math.cos(a) * d.radius * ri,
      Math.sin(a) * d.radius * ri * 0.96,
      d.size * R * 0.01,
      (0.35 + d.radius * 0.4) * twinkle,
    );
  }
  ctx.fillStyle = 'rgba(255,255,255,0.18)';
  ctx.beginPath();
  ctx.ellipse(-ri * 0.42, -ri * 0.5, ri * 0.32, ri * 0.13, -0.65, 0, Math.PI * 2);
  ctx.fill();

  // -- the wave ribbon
  ctx.beginPath();
  ctx.arc(0, 0, R * 0.985, 0, Math.PI * 2);
  ctx.clip();
  const amp = R * (0.2 + energy * 0.16 + level * 0.3);
  const speed = 1 + spin * 0.35 + level * 2;
  ctx.shadowColor = rgba(C.glow, 1);
  ctx.shadowBlur = R * 0.04;
  for (let k = 0; k < 9; k++) {
    const centreStrand = k === 4;
    ctx.strokeStyle = rgba(C.line, centreStrand ? 0.95 : 0.18 + (4 - Math.abs(k - 4)) * 0.09);
    ctx.lineWidth = Math.max(0.8, R * (centreStrand ? 0.009 : 0.004));
    ctx.beginPath();
    for (let i = 0; i <= 120; i++) {
      const u = (i / 120) * 2 - 1;
      const envelope = Math.exp(-u * u * 2.3);
      const y =
        Math.sin(u * Math.PI * 2.7 + t * speed + (k - 4) * 0.22) *
          envelope *
          amp *
          (1 - Math.abs(k - 4) * 0.05) +
        Math.sin(u * Math.PI * 4.6 - t * speed * 1.3 + k * 0.1) * envelope * amp * 0.22;
      const x = u * R * 0.98;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
  }
  ctx.shadowBlur = 0;
  // a bright point where the strands meet
  g = ctx.createRadialGradient(0, 0, 0, 0, 0, R * 0.16);
  g.addColorStop(0, rgba(C.core, 0.55 + energy * 0.35));
  g.addColorStop(1, rgba(C.glow, 0));
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.arc(0, 0, R * 0.16, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  // -- reflections on the glass
  ctx.save();
  ctx.translate(cx, cy);
  ctx.strokeStyle = 'rgba(255,255,255,0.32)';
  ctx.lineWidth = Math.max(1.5, R * 0.03);
  ctx.beginPath();
  ctx.arc(0, 0, R * 0.9, Math.PI * 1.08, Math.PI * 1.42);
  ctx.stroke();
  ctx.strokeStyle = 'rgba(255,255,255,0.12)';
  ctx.lineWidth = Math.max(1, R * 0.018);
  ctx.beginPath();
  ctx.arc(0, 0, R * 0.9, Math.PI * 0.12, Math.PI * 0.36);
  ctx.stroke();
  g = ctx.createRadialGradient(-R * 0.42, -R * 0.5, 0, -R * 0.42, -R * 0.5, R * 0.5);
  g.addColorStop(0, 'rgba(255,255,255,0.16)');
  g.addColorStop(1, 'rgba(255,255,255,0)');
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.arc(-R * 0.42, -R * 0.5, R * 0.5, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  ORBITS.forEach((orbit, index) => drawOrbit(orbit, index, true));
  ctx.restore();
}
