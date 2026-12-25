/** Which screens live inside Settings, and in what order its menu lists them. */

import type { IconName } from '@/components/primitives';
import { SCREEN_TITLES, type Screen } from './store';

/** The pages that live inside Settings, in menu order. */
export const SETTINGS_SECTIONS: { screen: Screen; label: string; icon: IconName }[] = [
  { screen: 'settings', label: 'General', icon: 'sliders' },
  { screen: 'models', label: SCREEN_TITLES.models, icon: 'cpu' },
  { screen: 'integrations', label: SCREEN_TITLES.integrations, icon: 'plug' },
  { screen: 'databases', label: SCREEN_TITLES.databases, icon: 'database' },
  { screen: 'memory', label: SCREEN_TITLES.memory, icon: 'brain' },
  { screen: 'activity', label: SCREEN_TITLES.activity, icon: 'activity' },
  { screen: 'privacy', label: SCREEN_TITLES.privacy, icon: 'shield' },
];

/** Tool screens opened from Integrations; they keep Integrations selected. */
export const SETTINGS_SUB_SCREENS: Partial<Record<Screen, Screen>> = {
  browser: 'integrations',
  terminal: 'integrations',
};

export function isSettingsScreen(screen: Screen): boolean {
  return screen in SETTINGS_SUB_SCREENS || SETTINGS_SECTIONS.some((s) => s.screen === screen);
}
