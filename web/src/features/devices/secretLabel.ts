/** The text key naming the secret field (placeholder and accessible name alike): a new value, or one replacing the saved one. */
export const secretLabelKey = (exists?: boolean) => (exists ? 'devices.ask.secretReplace' : 'devices.ask.secretNew') as 'devices.ask.secretReplace' | 'devices.ask.secretNew'
