/** What the help under an offline device says it takes to let Harness use it: a phone opens the app, a Mac opens the
 *  menu bar app (or the command when it was installed in the terminal), the other computers use the command. */
export const offlineHelpKey = (os: string) => (os === 'android' ? 'devices.offlineHelp.android' : os === 'darwin' ? 'devices.offlineHelp.mac' : 'devices.offlineHelp')
