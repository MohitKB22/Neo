import { useEffect } from 'react';
import { appStore, askPrivia, navigate, SCREEN_TITLES, type Screen } from '@/lib/store';
import { Icon, Logo, type IconName } from './primitives';

type MenuItem = {
  screen: Screen;
  icon: IconName;
  description: string;
};

const MENU_GROUPS: { title: string; items: MenuItem[] }[] = [
  {
    title: 'Assistant',
    items: [
      { screen: 'home', icon: 'home', description: 'Your personal command dashboard' },
      { screen: 'workspace', icon: 'chat', description: 'Chat, ask, write and research' },
      { screen: 'voice', icon: 'mic', description: 'Talk with PRIVIA hands-free' },
      { screen: 'notebook', icon: 'notebook', description: 'Ask questions about your sources' },
    ],
  },
  {
    title: 'Personal workspace',
    items: [
      { screen: 'files', icon: 'files', description: 'Browse your allowed folders' },
      { screen: 'memory', icon: 'brain', description: 'Search and manage saved memory' },
      { screen: 'notes', icon: 'note', description: 'Capture ideas and notes' },
      { screen: 'planner', icon: 'calendar', description: 'Organise events and your day' },
      { screen: 'email', icon: 'mail', description: 'Read and prepare email drafts' },
    ],
  },
  {
    title: 'Control room',
    items: [
      { screen: 'models', icon: 'cpu', description: 'Choose local or cloud AI models' },
      { screen: 'integrations', icon: 'plug', description: 'Manage connected services' },
      { screen: 'activity', icon: 'activity', description: 'Review actions and audit history' },
      { screen: 'privacy', icon: 'shield', description: 'Permissions and data controls' },
      { screen: 'settings', icon: 'settings', description: 'Configure your PRIVIA app' },
    ],
  },
  {
    title: 'Advanced tools',
    items: [
      { screen: 'browser', icon: 'globe', description: 'Read and research web pages' },
      { screen: 'terminal', icon: 'terminal', description: 'Run approved developer commands' },
    ],
  },
];

export function PanelMenu() {
  const open = appStore.useStore((state) => state.panelMenuOpen);
  const current = appStore.useStore((state) => state.screen);
  const online = appStore.useStore((state) => state.backendOnline);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') appStore.setState({ panelMenuOpen: false });
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open]);

  if (!open) return null;

  const close = () => appStore.setState({ panelMenuOpen: false });
  const startChat = () => askPrivia('', { send: false, newConversation: true });
  const planDay = () => askPrivia('What is on my calendar today?', { newConversation: true });

  return (
    <div
      className="fixed inset-0 z-[90] flex items-start justify-center bg-black/80 p-3 backdrop-blur-md sm:p-6"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) close();
      }}
    >
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="privia-command-menu-title"
        className="relative flex max-h-[calc(100vh-1.5rem)] w-full max-w-6xl flex-col overflow-hidden rounded-3xl border border-brand-line bg-graphite-950 shadow-[0_0_90px_rgba(168,50,54,0.28)] sm:max-h-[calc(100vh-3rem)]"
      >
        <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_top_left,rgba(168,50,54,0.2),transparent_42%)]" />
        <header className="relative flex items-center justify-between gap-4 border-b border-white/[0.08] px-5 py-4 sm:px-7">
          <div className="flex min-w-0 items-center gap-3">
            <Logo className="h-9 w-9 shrink-0" />
            <div className="min-w-0">
              <p className="text-xs font-semibold uppercase tracking-[0.24em] text-graphite-100">
                PRIVIA
              </p>
              <h2 id="privia-command-menu-title" className="mt-0.5 text-lg font-semibold text-white">
                Command Menu
              </h2>
            </div>
            <span className="ml-2 hidden items-center gap-2 rounded-full border border-white/[0.08] bg-graphite-900/80 px-3 py-1.5 text-xs text-graphite-300 sm:inline-flex">
              <span className={online ? 'h-1.5 w-1.5 rounded-full bg-ok' : 'h-1.5 w-1.5 rounded-full bg-danger'} />
              {online ? 'Assistant online' : 'Assistant offline'}
            </span>
          </div>
          <button
            type="button"
            onClick={close}
            className="btn-icon h-10 w-10 border border-white/[0.08] bg-graphite-900/80"
            aria-label="Close command menu"
            title="Close (Esc)"
          >
            <Icon name="x" className="h-5 w-5" />
          </button>
        </header>

        <div className="relative min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-7 sm:py-6">
          <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
            <div>
              <p className="text-xs font-medium uppercase tracking-[0.18em] text-brand">
                All sections in one place
              </p>
              <p className="mt-1 text-sm text-graphite-400">
                Pick a destination or launch a common action.
              </p>
            </div>
            <span className="text-xs text-graphite-500">
              {MENU_GROUPS.reduce((count, group) => count + group.items.length, 0)} destinations
            </span>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
            {MENU_GROUPS.map((group) => (
              <section
                key={group.title}
                className="rounded-2xl border border-white/[0.07] bg-graphite-900/70 p-3"
              >
                <h3 className="px-2 pb-3 pt-1 text-[0.68rem] font-semibold uppercase tracking-[0.16em] text-graphite-500">
                  {group.title}
                </h3>
                <div className="space-y-1">
                  {group.items.map((item) => {
                    const active = current === item.screen;
                    return (
                      <button
                        key={item.screen}
                        type="button"
                        onClick={() => navigate(item.screen)}
                        aria-current={active ? 'page' : undefined}
                        className={
                          active
                            ? 'group flex w-full items-center gap-3 rounded-xl border border-brand-line bg-brand-soft px-3 py-3 text-left shadow-[0_0_22px_rgba(168,50,54,0.12)]'
                            : 'group flex w-full items-center gap-3 rounded-xl border border-transparent px-3 py-3 text-left transition hover:border-white/[0.08] hover:bg-white/[0.04]'
                        }
                      >
                        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-white/[0.07] bg-graphite-800 text-graphite-200 group-hover:border-brand-line group-hover:text-white">
                          <Icon name={item.icon} className="h-[18px] w-[18px]" />
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm font-medium text-graphite-100">
                            {SCREEN_TITLES[item.screen]}
                          </span>
                          <span className="mt-0.5 block text-xs leading-4 text-graphite-500">
                            {item.description}
                          </span>
                        </span>
                        {active ? <span className="h-2 w-2 shrink-0 rounded-full bg-brand" /> : null}
                      </button>
                    );
                  })}
                </div>
              </section>
            ))}
          </div>

          <section className="mt-5 rounded-2xl border border-brand-line/70 bg-gradient-to-r from-brand-soft/70 via-graphite-900 to-graphite-900 p-4 sm:p-5">
            <div className="mb-3 flex items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold text-white">Quick launch</h3>
                <p className="mt-1 text-xs text-graphite-400">One click to start common tasks.</p>
              </div>
              <Icon name="workspace" className="h-5 w-5 text-brand" />
            </div>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
              <button type="button" onClick={startChat} className="btn-ghost justify-start">
                <Icon name="chat" className="h-4 w-4" /> New chat
              </button>
              <button type="button" onClick={() => navigate('files')} className="btn-ghost justify-start">
                <Icon name="search" className="h-4 w-4" /> Search files
              </button>
              <button type="button" onClick={() => navigate('memory')} className="btn-ghost justify-start">
                <Icon name="brain" className="h-4 w-4" /> Search memory
              </button>
              <button type="button" onClick={() => navigate('voice')} className="btn-ghost justify-start">
                <Icon name="mic" className="h-4 w-4" /> Voice mode
              </button>
              <button type="button" onClick={planDay} className="btn-ghost col-span-2 justify-start sm:col-span-1">
                <Icon name="calendar" className="h-4 w-4" /> Plan my day
              </button>
            </div>
          </section>

          <footer className="mt-5 flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.07] pt-4 text-xs text-graphite-500">
            <span>PRIVIA · Your space. Your intelligence.</span>
            <span>Actions continue through PRIVIA permissions and approval checks.</span>
          </footer>
        </div>
      </section>
    </div>
  );
}
