import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { appStore } from '@/lib/store';
import { isSettingsScreen } from '@/lib/settings';
import { SettingsLayout } from './SettingsLayout';

describe('SettingsLayout', () => {
  it('lists the seven Settings pages and marks the current one', () => {
    render(
      <SettingsLayout current="models">
        <p>Model hub body</p>
      </SettingsLayout>,
    );
    const menu = screen.getByRole('navigation', { name: 'Settings' });
    const labels = Array.from(menu.querySelectorAll('button')).map((b) => b.textContent);
    expect(labels).toEqual([
      'General',
      'AI Model Hub',
      'Integrations',
      'Databases',
      'Memory',
      'Activity',
      'Privacy Center',
    ]);
    expect(screen.getByRole('button', { name: 'AI Model Hub' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(screen.getByText('Model hub body')).toBeInTheDocument();
  });

  it('navigates between pages and keeps Integrations selected on its tool screens', () => {
    appStore.setState({ screen: 'terminal' });
    render(
      <SettingsLayout current="terminal">
        <p>Terminal</p>
      </SettingsLayout>,
    );
    expect(screen.getByRole('button', { name: 'Integrations' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Privacy Center' }));
    expect(appStore.getState().screen).toBe('privacy');
  });

  it('knows which screens belong to Settings', () => {
    expect(isSettingsScreen('privacy')).toBe(true);
    expect(isSettingsScreen('browser')).toBe(true);
    expect(isSettingsScreen('notes')).toBe(false);
    expect(isSettingsScreen('home')).toBe(false);
  });
});
