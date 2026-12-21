/** The theme's colours as "r,g,b", read from the CSS variables in index.css. */
export interface OrbPalette {
  accent: string;
  hi: string;
  pale: string;
  strong: string;
  deep: string;
  ink: string;
}

const FALLBACK: OrbPalette = {
  accent: '47,134,255',
  hi: '110,176,255',
  pale: '205,227,255',
  strong: '22,92,222',
  deep: '12,48,118',
  ink: '4,12,30',
};

export function themePalette(): OrbPalette {
  if (typeof document === 'undefined') return FALLBACK;
  const css = getComputedStyle(document.documentElement);
  const read = (name: string, fallback: string) => {
    const value = css.getPropertyValue(name).trim();
    return value ? value.split(/[\s,]+/).join(',') : fallback;
  };
  return {
    accent: read('--c-accent', FALLBACK.accent),
    hi: read('--c-accent-hi', FALLBACK.hi),
    pale: read('--c-accent-pale', FALLBACK.pale),
    strong: read('--c-accent-strong', FALLBACK.strong),
    deep: read('--c-accent-deep', FALLBACK.deep),
    ink: read('--c-accent-ink', FALLBACK.ink),
  };
}
