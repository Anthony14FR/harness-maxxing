/** The failure of the Mac app download, kept as a kind and its detail: the message is written when it is drawn, so it
 *  follows the UI language when the dictionary arrives late. */
export type MacError = { kind: 'tool' | 'failed' | 'network'; detail?: string }

export function macError(status: number, body: { error?: string; message?: string }): MacError {
  return body.error === 'sign_tool_missing' ? { kind: 'tool' } : { kind: 'failed', detail: body.message || String(status) }
}

export function macErrorText(t: (key: any, vars?: any) => string, e: MacError): string {
  if (e.kind === 'tool') return t('devices.add.macAppNoTool')
  return t('devices.add.macAppFailed', { message: e.kind === 'network' ? t('common.networkError') : e.detail ?? '' })
}

/** What the help under a device says it takes to let Harness use it: a phone opens the app, a Mac opens the menu bar app
 *  (or the command when it was installed in the terminal), the other computers use the command. */
export const offlineHelpKey = (os: string) => (os === 'android' ? 'devices.offlineHelp.android' : os === 'darwin' ? 'devices.offlineHelp.mac' : 'devices.offlineHelp')
