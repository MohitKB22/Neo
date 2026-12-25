/**
 * Neo's mark: an "N" drawn in one glowing line, with the core where the
 * strokes cross and an orbit around it. Drawn inline in the theme's colours,
 * on its dark tile (the app icon) or on its own (the sidebar).
 *
 * The same geometry is drawn by scripts/make_icons.py for the app and tray
 * icons, and saved as the site's and window's favicon.
 */

import { useId } from 'react';

/** The orbit: an ellipse round the centre, tilted 20° anticlockwise. */
const ORBIT_BACK = 'M 158 512 A 354 115 0 0 1 866 512';
const ORBIT_FRONT = 'M 158 512 A 354 115 0 0 0 866 512';
const N_PATH = 'M 347 710 V 314 L 677 710 V 314';

export function NeoMark({
  tile = false,
  className = 'h-7 w-7',
  label = 'Neo',
}: {
  tile?: boolean;
  className?: string;
  /** Accessible name; pass '' when the mark sits next to the word "Neo". */
  label?: string;
}) {
  const id = useId().replace(/:/g, '');
  const a11y = label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': true };
  return (
    <svg viewBox={tile ? '100 100 824 824' : '150 150 724 724'} className={className} {...a11y}>
      <defs>
        <linearGradient id={`${id}-tile`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#0d1726" />
          <stop offset="1" stopColor="#03060b" />
        </linearGradient>
        <radialGradient id={`${id}-halo`} cx="0.5" cy="0.5" r="0.62">
          <stop offset="0" style={{ stopColor: 'rgb(var(--c-accent))', stopOpacity: 0.32 }} />
          <stop offset="1" style={{ stopColor: 'rgb(var(--c-accent))', stopOpacity: 0 }} />
        </radialGradient>
        <radialGradient id={`${id}-core`}>
          <stop offset="0" stopColor="#ffffff" />
          <stop offset="1" style={{ stopColor: 'rgb(var(--c-accent))' }} />
        </radialGradient>
        <filter id={`${id}-glow`} x="-30%" y="-30%" width="160%" height="160%">
          <feGaussianBlur stdDeviation="14" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>
      {tile ? (
        <>
          <rect x="100" y="100" width="824" height="824" rx="186" fill={`url(#${id}-tile)`} />
          <rect x="100" y="100" width="824" height="824" rx="186" fill={`url(#${id}-halo)`} />
        </>
      ) : null}
      <g transform="rotate(-20 512 512)" fill="none" strokeLinecap="round">
        <path
          d={ORBIT_BACK}
          strokeWidth={tile ? 16 : 18}
          style={{ stroke: 'rgb(var(--c-accent-hi))' }}
          strokeOpacity={tile ? 0.4 : 0.32}
        />
      </g>
      <path
        d={N_PATH}
        fill="none"
        strokeWidth={tile ? 56 : 66}
        strokeLinecap="round"
        strokeLinejoin="round"
        style={{ stroke: 'rgb(var(--c-accent-pale))' }}
        filter={`url(#${id}-glow)`}
      />
      <circle cx="512" cy="512" r="62" fill={`url(#${id}-core)`} filter={`url(#${id}-glow)`} />
      <g transform="rotate(-20 512 512)" fill="none" strokeLinecap="round">
        <path
          d={ORBIT_FRONT}
          strokeWidth={tile ? 22 : 20}
          style={{ stroke: 'rgb(var(--c-accent-hi))' }}
          filter={`url(#${id}-glow)`}
        />
      </g>
      {tile ? (
        <rect
          x="103"
          y="103"
          width="818"
          height="818"
          rx="183"
          fill="none"
          strokeWidth="6"
          style={{ stroke: 'rgb(var(--c-accent-hi) / 0.18)' }}
        />
      ) : null}
    </svg>
  );
}
