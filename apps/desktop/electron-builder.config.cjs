/**
 * Installers for macOS and Windows. See docs/RELEASING.md.
 *
 *   npm run build && npm run build:electron
 *   npx electron-builder --config electron-builder.config.cjs --mac dmg --arm64
 *   (or --win nsis msi --x64)
 *
 * packaging/collect_artifacts.py then copies the results to release/ under the
 * stable names the website links to (PRIVIA-<version>-<platform>-<arch>.<ext>).
 *
 * macOS: signed ad hoc unless APPLE_SIGNING_IDENTITY (with CSC_LINK and
 * CSC_KEY_PASSWORD) is set, in which case the app is signed with that identity
 * and notarized with APPLE_ID, APPLE_APP_SPECIFIC_PASSWORD and APPLE_TEAM_ID.
 */

const identity = (process.env.APPLE_SIGNING_IDENTITY || '')
  .replace(/^Developer ID Application:\s*/, '')
  .trim();

module.exports = {
  appId: 'app.privia.desktop',
  productName: 'PRIVIA',
  copyright: 'Copyright PRIVIA Contributors. Apache-2.0.',
  directories: { output: 'release-build', buildResources: 'assets' },
  files: ['dist/**/*', 'dist-electron/**/*', 'package.json', '!**/*.map'],
  extraResources: [
    // The backend, built by packaging/backend/build_sidecar.py.
    { from: 'resources/backend', to: 'backend' },
    // The menu-bar icons, drawn by scripts/make_icons.py.
    {
      from: 'assets',
      to: 'icons',
      filter: ['icon.png', 'tray.png', 'trayTemplate.png', 'trayTemplate@2x.png'],
    },
  ],
  asar: true,
  electronLanguages: ['en-US', 'en-GB', 'hi'],
  publish: null,

  mac: {
    category: 'public.app-category.productivity',
    icon: 'assets/icon.png',
    minimumSystemVersion: '11.0',
    identity: identity || '-',
    notarize: Boolean(identity && process.env.APPLE_ID),
    hardenedRuntime: true,
    gatekeeperAssess: false,
    entitlements: 'packaging/entitlements.mac.plist',
    entitlementsInherit: 'packaging/entitlements.mac.plist',
    extendInfo: {
      NSMicrophoneUsageDescription:
        'PRIVIA listens only while you talk to it (the mic button, Quick Talk or the shortcut), so you can speak to your assistant.',
    },
  },
  dmg: { writeUpdateInfo: false },

  win: { icon: 'assets/icon.png', target: ['nsis', 'msi'] },
  nsis: {
    oneClick: false,
    perMachine: false,
    allowToChangeInstallationDirectory: true,
    differentialPackage: false,
  },
  msi: { oneClick: false, perMachine: false },
};
