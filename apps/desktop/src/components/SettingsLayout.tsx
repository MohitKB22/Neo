import type { ReactNode } from 'react';
import { navigate, type Screen } from '@/lib/store';
import { SETTINGS_SECTIONS, SETTINGS_SUB_SCREENS } from '@/lib/settings';
import { Icon } from './primitives';

/**
 * Settings is one place with its own menu: General, AI Model Hub, Integrations,
 * Activity and the Privacy Center. Every page keeps its own address (screen),
 * so links such as "open the Privacy Center" still land on the right page.
 */
export function SettingsLayout({ current, children }: { current: Screen; children: ReactNode }) {
  const active = SETTINGS_SUB_SCREENS[current] ?? current;
  return (
    <div className="flex h-full min-h-0">
      <nav
        aria-label="Settings"
        className="w-[220px] shrink-0 overflow-y-auto border-r border-graphite-800 bg-graphite-950 px-3 py-5"
      >
        <p className="px-3 pb-2.5 text-[0.68rem] font-semibold uppercase tracking-[0.14em] text-graphite-500">
          Settings
        </p>
        <ul className="space-y-1">
          {SETTINGS_SECTIONS.map((section) => {
            const isActive = active === section.screen;
            return (
              <li key={section.screen}>
                <button
                  type="button"
                  onClick={() => navigate(section.screen)}
                  aria-current={isActive ? 'page' : undefined}
                  className={`group flex h-10 w-full items-center gap-3 rounded-xl px-3.5 text-[0.875rem] transition-colors ${
                    isActive
                      ? 'nav-active font-medium text-white'
                      : 'text-graphite-300 hover:bg-white/[0.04] hover:text-graphite-100'
                  }`}
                >
                  <Icon
                    name={section.icon}
                    strokeWidth={isActive ? 2 : 1.75}
                    className={`h-[18px] w-[18px] shrink-0 ${
                      isActive ? 'text-white' : 'text-graphite-400 group-hover:text-graphite-200'
                    }`}
                  />
                  <span className="truncate">{section.label}</span>
                </button>
              </li>
            );
          })}
        </ul>
      </nav>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
