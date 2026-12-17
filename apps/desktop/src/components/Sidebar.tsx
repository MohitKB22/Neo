import { MOD_LABEL } from '@/hooks/useHotkeys';
import { appStore, navigate, requestTalk, SCREEN_TITLES, type Screen } from '@/lib/store';
import { toggleSidebar } from '@/lib/preferences';
import { statusStore } from '@/lib/status';
import { Wordmark } from './Decor';
import { Icon, Kbd, type IconName } from './primitives';

const GROUPS: { screen: Screen; icon: IconName }[][] = [
  [
    { screen: 'home', icon: 'home' },
    { screen: 'workspace', icon: 'chat' },
    { screen: 'notebook', icon: 'notebook' },
    { screen: 'voice', icon: 'mic' },
  ],
  [
    { screen: 'files', icon: 'files' },
    { screen: 'memory', icon: 'brain' },
    { screen: 'notes', icon: 'note' },
    { screen: 'planner', icon: 'calendar' },
    { screen: 'email', icon: 'mail' },
  ],
  [
    { screen: 'models', icon: 'cpu' },
    { screen: 'integrations', icon: 'plug' },
    { screen: 'activity', icon: 'activity' },
    { screen: 'privacy', icon: 'shield' },
    { screen: 'settings', icon: 'settings' },
  ],
];

/** Sub-screens that belong to a sidebar item. */
const PARENT: Partial<Record<Screen, Screen>> = {
  browser: 'integrations',
  terminal: 'integrations',
};

/**
 * The sidebar works like a toggle: a slim icon rail by default, opened to full
 * width with the panel button at its top (or Cmd/Ctrl+B) when it is needed.
 */
export function Sidebar() {
  const current = appStore.useStore((state) => state.screen);
  const collapsed = appStore.useStore((state) => state.sidebarCollapsed);
  const active = PARENT[current] ?? current;
  const toggleLabel = collapsed ? 'Open sidebar' : 'Close sidebar';

  return (
    <nav
      aria-label="Main"
      className={`relative z-20 flex shrink-0 flex-col border-r border-white/[0.06] bg-[#0c0809]/85 backdrop-blur-xl transition-[width] duration-200 ${
        collapsed ? 'w-[68px]' : 'w-[232px]'
      }`}
    >
      <div className="titlebar-inset drag-region">
        <div className={`flex h-16 items-center ${collapsed ? 'justify-center' : 'pl-5 pr-3'}`}>
          {!collapsed ? <Wordmark /> : null}
          <button
            type="button"
            onClick={toggleSidebar}
            aria-label={toggleLabel}
            aria-expanded={!collapsed}
            title={`${toggleLabel} (${MOD_LABEL}B)`}
            className={`no-drag group relative flex h-9 w-9 items-center justify-center rounded-lg text-graphite-400 transition-colors hover:bg-white/[0.06] hover:text-white ${
              collapsed ? '' : 'ml-auto'
            }`}
          >
            {collapsed ? (
              <>
                <span className="transition-opacity group-hover:opacity-0 group-focus-visible:opacity-0">
                  <Wordmark collapsed />
                </span>
                <Icon
                  name="expand"
                  className="absolute h-[18px] w-[18px] opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100"
                />
              </>
            ) : (
              <Icon name="collapse" className="h-[18px] w-[18px]" />
            )}
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto overflow-x-hidden px-3 pb-3 pt-1">
        {GROUPS.map((group, index) => (
          <ul key={index} className={`space-y-1 ${index > 0 ? 'mt-4' : ''}`}>
            {group.map((item) => {
              const isActive = active === item.screen;
              const label = SCREEN_TITLES[item.screen];
              return (
                <li key={item.screen}>
                  <button
                    type="button"
                    onClick={() => navigate(item.screen)}
                    aria-current={isActive ? 'page' : undefined}
                    aria-label={label}
                    title={collapsed ? label : undefined}
                    className={`group flex h-10 w-full items-center rounded-xl text-[0.875rem] transition-colors ${
                      collapsed ? 'justify-center' : 'gap-3 px-3.5'
                    } ${
                      isActive
                        ? 'nav-active font-medium text-white'
                        : 'text-graphite-300 hover:bg-white/[0.04] hover:text-graphite-100'
                    }`}
                  >
                    <Icon
                      name={item.icon}
                      strokeWidth={isActive ? 2 : 1.75}
                      className={`h-[18px] w-[18px] shrink-0 ${
                        isActive ? 'text-white' : 'text-graphite-400 group-hover:text-graphite-200'
                      }`}
                    />
                    {!collapsed ? (
                      <span className="truncate">
                        {item.screen === 'home' ? 'Home · Agent' : label}
                      </span>
                    ) : null}
                  </button>
                </li>
              );
            })}
          </ul>
        ))}
      </div>

      <QuickTalk collapsed={collapsed} />
      <DataStaysLocal collapsed={collapsed} />
    </nav>
  );
}

/** Talk to PRIVIA from any screen; the shortcut does the same from any app. */
function QuickTalk({ collapsed }: { collapsed: boolean }) {
  const shortcut = (
    <span className="flex gap-0.5">
      <Kbd>{MOD_LABEL}</Kbd>
      <Kbd>⇧</Kbd>
      <Kbd>Space</Kbd>
    </span>
  );
  if (collapsed) {
    return (
      <button
        type="button"
        onClick={requestTalk}
        aria-label="Quick Talk"
        title="Quick Talk: talk to PRIVIA from anywhere"
        className="mx-auto mb-2 flex h-11 w-11 items-center justify-center rounded-xl border border-brand-line bg-brand-soft text-graphite-100 shadow-[0_0_18px_-8px_rgba(229,72,77,0.9)] transition-colors hover:bg-brand/30"
      >
        <Icon name="mic" className="h-[18px] w-[18px]" />
      </button>
    );
  }
  return (
    <button
      type="button"
      onClick={requestTalk}
      className="mx-3 mb-2 rounded-xl border border-brand-line bg-brand-soft px-3 py-2.5 text-left shadow-[0_0_22px_-10px_rgba(229,72,77,0.9)] transition-colors hover:bg-brand/25"
    >
      <span className="flex items-center gap-2 text-sm font-medium text-white">
        <Icon name="mic" className="h-4 w-4" />
        Quick Talk
      </span>
      <span
        className="mt-1.5 flex items-center justify-between gap-2 whitespace-nowrap text-2xs text-graphite-400"
        title="Works from any app"
      >
        Any app {shortcut}
      </span>
    </button>
  );
}

/** The privacy promise, kept true: it changes the moment cloud processing is on. */
function DataStaysLocal({ collapsed }: { collapsed: boolean }) {
  const status = statusStore.useStore((state) => state.status);
  const online = appStore.useStore((state) => state.backendOnline);

  const cloudOn = Boolean(status?.privacy.data_leaving_device);
  const local = status?.models.local;
  const title = !online
    ? 'Assistant offline'
    : cloudOn
      ? 'Cloud processing is on'
      : 'Your data stays local';
  const detail = !online
    ? 'The local backend is not responding'
    : !status
      ? 'Connecting…'
      : local?.available
        ? `${local.model} · on device`
        : 'Offline planner · on device';
  const dot = !online ? 'bg-danger' : cloudOn ? 'bg-caution' : 'bg-brand';

  if (collapsed) {
    return (
      <button
        type="button"
        onClick={() => navigate('privacy')}
        title={`${title} · ${detail}`}
        className="relative mx-auto mb-2 flex h-9 w-9 items-center justify-center rounded-lg border border-white/[0.06] bg-graphite-850/70 text-graphite-300 hover:border-graphite-700"
      >
        <Icon name="shield" className="h-4 w-4" />
        <span className={`absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full ${dot}`} />
      </button>
    );
  }

  return (
    <button
      type="button"
      onClick={() => navigate('privacy')}
      title={local?.detail ?? title}
      className="mx-3 mb-2 flex items-center gap-3 rounded-xl border border-white/[0.06] bg-graphite-850/70 px-3 py-2.5 text-left transition-colors hover:border-graphite-700"
    >
      <Icon name="shield" className="h-[18px] w-[18px] shrink-0 text-graphite-300" />
      <span className="min-w-0">
        <span className="flex items-center gap-1.5 text-xs font-medium text-graphite-100">
          <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dot}`} />
          <span className="truncate">{title}</span>
        </span>
        <span className="mt-0.5 block truncate text-2xs text-graphite-500">{detail}</span>
      </span>
    </button>
  );
}
