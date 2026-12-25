import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { PriviaBridge, ShellSettings } from '@/lib/connection';
import { MenuBarStartup } from './Settings';

function desktop(platform: string, initial: Partial<ShellSettings> = {}) {
  let current: ShellSettings = {
    startHidden: false,
    keepRunning: true,
    shortcut: 'CommandOrControl+Shift+Space',
    openAtLogin: false,
    ...initial,
  };
  const setShellSettings = vi.fn(async (patch: Partial<ShellSettings>) => {
    current = { ...current, ...patch };
    return current;
  });
  window.privia = {
    platform,
    getShellSettings: async () => current,
    setShellSettings,
  } as unknown as PriviaBridge;
  return setShellSettings;
}

afterEach(() => {
  delete window.privia;
});

describe('Settings › General › Startup (desktop app)', () => {
  it('opening at login also starts quietly in the menu bar', async () => {
    const set = desktop('darwin');
    render(<MenuBarStartup />);
    const atLogin = await screen.findByRole('switch', { name: /Open Neo when you log in/ });
    expect(screen.getByText(/Neo waits in the menu bar/)).toBeInTheDocument();
    fireEvent.click(atLogin);
    await waitFor(() => expect(set).toHaveBeenCalledWith({ openAtLogin: true, startHidden: true }));
    await waitFor(() =>
      expect(screen.getByRole('switch', { name: 'Start in the menu bar' })).toBeChecked(),
    );

    fireEvent.click(screen.getByRole('switch', { name: /Open Neo when you log in/ }));
    await waitFor(() => expect(set).toHaveBeenLastCalledWith({ openAtLogin: false }));
  });

  it('says taskbar tray on Windows, and closing can quit instead', async () => {
    const set = desktop('win32');
    render(<MenuBarStartup />);
    expect(
      await screen.findByRole('switch', { name: 'Start in the taskbar tray' }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('switch', { name: /Keep running when the window closes/ }));
    await waitFor(() => expect(set).toHaveBeenCalledWith({ keepRunning: false }));
  });

  it('shows nothing in a browser', () => {
    const { container } = render(<MenuBarStartup />);
    expect(container).toBeEmptyDOMElement();
  });
});
