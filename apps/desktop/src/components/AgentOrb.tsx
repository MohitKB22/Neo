import { useEffect, useRef } from 'react';
import { themePalette } from '@/lib/theme';
import { colorsFromTheme, drawOrb, makeSprite, type OrbState } from '@/lib/orbArt';

export type { OrbState };

/** The moment a still orb is drawn at (reduced motion), chosen to look balanced. */
const STILL_TIME = 3.2;

/**
 * Neo's face: a glass bubble with a glowing inner sphere, waves and four orbits,
 * in the theme's colours (drawing in lib/orbArt.ts).
 *
 * Listening, ripples flow inward and the waves follow your voice; speaking, rings
 * ripple outward and everything pulses with Neo's voice; thinking, the orbits and
 * a scan spin up. With reduced motion it is drawn once per state and holds still.
 * Drawing stops whenever the window is hidden (requestAnimationFrame pauses).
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

    const colors = colorsFromTheme(themePalette());
    const sprite = makeSprite(colors);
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

    const draw = (time: number) => {
      const current = stateRef.current;
      const voice = current === 'listening' || current === 'speaking';
      const target = voice ? Math.min(1, levelRef.current * 3.2) : 0;
      // Rise fast, fall slower, so syllables read as pulses rather than flicker.
      smoothed += (target - smoothed) * (target > smoothed ? 0.45 : 0.12);
      const t = reduceMotion ? STILL_TIME : (time - started) / 1000;
      drawOrb(g, width, height, t, {
        state: current,
        level: reduceMotion ? 0 : smoothed,
        colors,
        sprite,
      });
    };

    const loop = (time: number) => {
      frame = requestAnimationFrame(loop);
      // A calm orb does not need 60 frames a second.
      const current = stateRef.current;
      const interval =
        current === 'offline' || current === 'muted' ? 66 : current === 'idle' ? 32 : 0;
      if (time - last < interval) return;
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
