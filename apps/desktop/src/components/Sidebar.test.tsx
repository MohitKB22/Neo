import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { appStore } from '@/lib/store';
import { Sidebar } from './Sidebar';

vi.mock('@/lib/preferences', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/preferences')>();
  return { ...actual, savePreferences: () => Promise.resolve({}) };
});

const SECTIONS = ['Home', 'AI Workspace', 'Voice', 'My Files', 'Notes', 'Settings'];
/** Removed in 2.1, or moved inside Settings. */
const NOT_IN_SIDEBAR = [
  'Notebook',
  'Memory',
  'Planner',
  'Email',
  'AI Model Hub',
  'Integrations',
  'Activity',
  'Privacy Center',
];

describe('Sidebar', () => {
  it('lists every section and marks the current one', () => {
    appStore.setState({ screen: 'notes', sidebarCollapsed: false });
    render(<Sidebar />);
    for (const label of SECTIONS) {
      expect(screen.getByRole('button', { name: label })).toBeInTheDocument();
    }
    for (const label of NOT_IN_SIDEBAR) {
      expect(screen.queryByRole('button', { name: label })).not.toBeInTheDocument();
    }
    expect(screen.getByRole('button', { name: 'Notes' })).toHaveAttribute('aria-current', 'page');
  });

  it('navigates, and opens and closes like a toggle', () => {
    appStore.setState({ screen: 'home', sidebarCollapsed: false });
    const { rerender } = render(<Sidebar />);
    fireEvent.click(screen.getByRole('button', { name: 'AI Workspace' }));
    expect(appStore.getState().screen).toBe('workspace');
    fireEvent.click(screen.getByRole('button', { name: 'Close sidebar' }));
    expect(appStore.getState().sidebarCollapsed).toBe(true);
    rerender(<Sidebar />);
    // Collapsed, it is an icon rail: every section is still one click away.
    for (const label of SECTIONS) {
      expect(screen.getByRole('button', { name: label })).toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole('button', { name: 'Open sidebar' }));
    expect(appStore.getState().sidebarCollapsed).toBe(false);
  });

  it('starts Quick Talk on Home', () => {
    appStore.setState({ screen: 'notes', sidebarCollapsed: true, talkRequest: 0 });
    render(<Sidebar />);
    fireEvent.click(screen.getByRole('button', { name: 'Quick Talk' }));
    expect(appStore.getState().screen).toBe('home');
    expect(appStore.getState().talkRequest).toBe(1);
  });

  it('keeps Settings highlighted on every page inside it', () => {
    for (const page of ['models', 'integrations', 'activity', 'privacy', 'terminal'] as const) {
      appStore.setState({ screen: page, sidebarCollapsed: false });
      const { unmount } = render(<Sidebar />);
      expect(screen.getByRole('button', { name: 'Settings' })).toHaveAttribute(
        'aria-current',
        'page',
      );
      unmount();
    }
  });
});
