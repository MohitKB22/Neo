import { useEffect, useRef } from 'react';
import { themePalette, type OrbPalette } from '@/lib/theme';

export type OrbState = 'idle' | 'listening' | 'thinking' | 'speaking' | 'muted' | 'offline';

interface Particle {
  angle: number;
  radius: number;
  speed: number;
  depth: number;
  size: number;
}

const SPIN: Record<OrbState, number> = {
  idle: 0.15,
  listening: 0.3,
  thinking: 1.2,
  speaking: 0.4,
  muted: 0.08,
  offline: 0.04,
};
const DRIFT: Record<OrbState, number> = {
  idle: 0.25,
  listening: 0.45,
  thinking: 1.6,
  speaking: 0.6,
  muted: 0.15,
  offline: 0.08,
};

function particles(count: number): Particle[] {
  let seed = 11;
  const random = () => {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647;
  };
  return Array.from({ length: count }, () => ({
    angle: random() * Math.PI * 2,
    radius: 2.2 + random() * 1.7,
    speed: 0.1 + random() * 0.4,
    depth: random(),
    size: 0.8 + random() * 2,
  }));
}

/** A small soft dot, drawn once and stamped for every particle (cheaper than blur). */
function glowSprite(c: OrbPalette): HTMLCanvasElement {
  const sprite = document.createElement('canvas');
  sprite.width = sprite.height = 32;
  const g = sprite.getContext('2d');
  if (g) {
    const gradient = g.createRadialGradient(16, 16, 0, 16, 16, 16);
    gradient.addColorStop(0, `rgba(${c.pale},1)`);
    gradient.addColorStop(0.25, `rgba(${c.hi},0.65)`);
    gradient.addColorStop(1, `rgba(${c.accent},0)`);
    g.fillStyle = gradient;
    g.fillRect(0, 0, 32, 32);
  }
  return sprite;
}

/**
 * PRIVIA's face: a glowing core in the theme colour, inside HUD rings and orbits.
 *
 * It breathes when idle, pulses with the voice while listening or speaking,
 * and spins up while thinking. With reduced motion it is drawn once and holds
 * still. Drawing stops whenever the window is hidden.
 */
export function AgentOrb({
  state,
  level = 0,
  reduceMotion = false,
  className = '',
}: {
  state: OrbState;
  level?: number;
  reduceMotion?: boolean;
  className?: string;
}) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const stateRef = useRef(state);
  const levelRef = useRef(level);
  stateRef.current = state;
  levelRef.current = level;
  // Animated, the loop reads the state each frame. Still, redraw on each change.
  const redraw = reduceMotion ? state : 'animated';

  useEffect(() => {
    const canvas = canvasRef.current;
    const g = canvas?.getContext('2d');
    if (!canvas || !g) return;

    const dots = particles(150);
    const c = themePalette();
    const sprite = glowSprite(c);
    let width = 0;
    let height = 0;
    let frame: number | null = null;
    let smoothed = 0;
    let last = 0;
    const started = performance.now();

    const resize = () => {
      const box = canvas.getBoundingClientRect();
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      width = Math.max(1, box.width);
      height = Math.max(1, box.height);
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      g.setTransform(ratio, 0, 0, ratio, 0, 0);
    };

    const ellipse = (
      cx: number,
      cy: number,
      rx: number,
      ry: number,
      rotation: number,
      alpha: number,
      lineWidth: number,
      dash?: number[],
    ) => {
      g.save();
      g.translate(cx, cy);
      g.rotate(rotation);
      g.beginPath();
      g.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
      g.strokeStyle = `rgba(${c.hi},${alpha})`;
      g.lineWidth = lineWidth;
      if (dash) g.setLineDash(dash);
      g.stroke();
      g.restore();
    };

    const arc = (
      cx: number,
      cy: number,
      r: number,
      start: number,
      length: number,
      color: string,
      lineWidth: number,
    ) => {
      g.beginPath();
      g.arc(cx, cy, r, start, start + length);
      g.strokeStyle = color;
      g.lineWidth = lineWidth;
      g.lineCap = 'round';
      g.stroke();
    };

    const draw = (time: number) => {
      const t = (time - started) / 1000;
      const current = stateRef.current;
      const voice = current === 'listening' || current === 'speaking';
      const target = voice ? Math.min(1, levelRef.current * 3.2) : 0;
      smoothed += (target - smoothed) * 0.25;
      const energy = smoothed;

      g.clearRect(0, 0, width, height);
      const cx = width / 2;
      const cy = height / 2;
      // The whole figure fits in the smaller side: orbits reach 3.1 R wide.
      const base = Math.min(width / 6.6, height / 5.6);
      const breathe = current === 'idle' && !reduceMotion ? Math.sin(t * 1.6) * 0.035 : 0;
      const R = base * (1 + breathe + energy * 0.12);
      const dim = current === 'offline' ? 0.45 : current === 'muted' ? 0.7 : 1;

      // Glow behind everything.
      const glow = g.createRadialGradient(cx, cy, R * 0.5, cx, cy, R * 3.4);
      glow.addColorStop(0, `rgba(${c.accent},${(0.42 + energy * 0.25) * dim})`);
      glow.addColorStop(1, `rgba(${c.accent},0)`);
      g.fillStyle = glow;
      g.fillRect(0, 0, width, height);

      const spin = SPIN[current] * (reduceMotion ? 0 : 1);
      g.save();
      g.globalAlpha = dim;
      g.shadowColor = `rgb(${c.accent})`;
      g.shadowBlur = 12;

      // HUD rings and ticks.
      ellipse(cx, cy, R * 2.55, R * 2.55, 0, 0.18, 1);
      ellipse(cx, cy, R * 2.25, R * 2.25, t * spin * 0.3, 0.45, 2.2, [
        R * 0.75,
        R * 0.22,
        R * 0.1,
        R * 0.22,
      ]);
      ellipse(cx, cy, R * 1.85, R * 1.85, -t * spin * 0.5, 0.65, 3, [R * 1.75, R * 0.38]);
      ellipse(cx, cy, R * 1.6, R * 1.6, 0, 0.35, 1.2);
      g.save();
      g.translate(cx, cy);
      g.rotate(-t * spin * 0.15);
      g.strokeStyle = `rgba(${c.hi},0.28)`;
      g.lineWidth = 1.2;
      g.shadowBlur = 0;
      g.beginPath();
      for (let i = 0; i < 120; i++) {
        const a = (i / 120) * Math.PI * 2;
        g.moveTo(Math.cos(a) * R * 2.62, Math.sin(a) * R * 2.62);
        g.lineTo(Math.cos(a) * (R * 2.62 + 6), Math.sin(a) * (R * 2.62 + 6));
      }
      g.stroke();
      g.restore();

      g.shadowBlur = 16;
      arc(cx, cy, R * 2.05, t * spin * 1.4, 1.2, `rgba(${c.hi},0.9)`, 3);
      arc(cx, cy, R * 2.05, t * spin * 1.4 + 3.2, 0.8, `rgba(${c.hi},0.7)`, 3);
      if (current === 'thinking') {
        arc(cx, cy, R * 1.72, t * 3.4, 2, `rgb(${c.pale})`, 3);
        arc(cx, cy, R * 2.4, -t * 2.4, 1.3, `rgba(${c.pale},0.8)`, 2.4);
      }
      if (voice && !reduceMotion) {
        for (let k = 0; k < 3; k++) {
          const phase = (t * 0.8 + k / 3) % 1;
          const size = R * (1.2 + phase * 1.6);
          ellipse(cx, cy, size, size, 0, (1 - phase) * 0.5 * (0.4 + energy), 1.6);
        }
      }

      // Atom-like orbits.
      const sway = reduceMotion ? 0 : Math.sin(t * 0.4) * 0.04;
      const orbit = reduceMotion ? 0 : t * 0.25;
      ellipse(cx, cy, R * 3.1, R * 0.62, -0.18 + sway, 0.75, 2.4);
      ellipse(cx, cy, R * 1.5, R * 0.55, 0.9 + orbit, 0.7, 2);
      ellipse(cx, cy, R * 1.5, R * 0.55, -0.9 - orbit, 0.7, 2);
      g.restore();

      // Particles on a flattened ring.
      const drift = DRIFT[current] * (reduceMotion ? 0 : 1);
      g.save();
      g.globalAlpha = dim;
      for (const dot of dots) {
        const a = dot.angle + t * dot.speed * drift;
        const x = cx + Math.cos(a) * dot.radius * R;
        const y = cy + Math.sin(a) * dot.radius * R * 0.62;
        const size = dot.size * 2.4;
        g.globalAlpha = dim * (0.3 + 0.6 * dot.depth);
        g.drawImage(sprite, x - size, y - size, size * 2, size * 2);
      }
      g.restore();

      // The core.
      const core = g.createRadialGradient(cx - R * 0.3, cy - R * 0.35, R * 0.05, cx, cy, R);
      if (current === 'offline') {
        core.addColorStop(0, '#cfd3da');
        core.addColorStop(0.4, '#596170');
        core.addColorStop(1, '#0b0d12');
      } else {
        core.addColorStop(0, '#f4f8ff');
        core.addColorStop(0.14, `rgb(${c.pale})`);
        core.addColorStop(0.38, `rgb(${c.accent})`);
        core.addColorStop(0.66, `rgb(${c.strong})`);
        core.addColorStop(0.9, `rgb(${c.deep})`);
        core.addColorStop(1, `rgb(${c.ink})`);
      }
      g.save();
      g.beginPath();
      g.arc(cx, cy, R, 0, Math.PI * 2);
      g.fillStyle = core;
      g.shadowColor = `rgba(${c.accent},1)`;
      g.shadowBlur = (50 + energy * 50) * dim;
      g.fill();
      g.restore();
    };

    const loop = (time: number) => {
      frame = requestAnimationFrame(loop);
      // A calm orb does not need 60 frames a second.
      const busy = stateRef.current !== 'idle' && stateRef.current !== 'offline';
      if (!busy && time - last < 32) return;
      last = time;
      draw(time);
    };

    const observer = new ResizeObserver(() => {
      resize();
      if (reduceMotion) draw(performance.now());
    });
    observer.observe(canvas);
    resize();
    if (reduceMotion) draw(performance.now());
    else frame = requestAnimationFrame(loop);

    return () => {
      observer.disconnect();
      if (frame !== null) cancelAnimationFrame(frame);
    };
  }, [reduceMotion, redraw]);

  return <canvas ref={canvasRef} className={className} aria-hidden="true" />;
}
