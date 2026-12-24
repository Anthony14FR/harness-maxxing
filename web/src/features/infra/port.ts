/** The SSH port of the connection form: an empty field is the default 22, anything else must be a whole number from 1
 * to 65535 written in digits (else null: the form says so and sends nothing, instead of replacing "0" by 22 behind the
 * user's back). Same rule as the ports of the E-mail page (features/mail/portTls.ts). */
export function sshPort(v: string): number | null {
  const s = v.trim()
  if (s === '') return 22
  if (!/^\d{1,5}$/.test(s)) return null
  const n = Number(s)
  return n >= 1 && n <= 65535 ? n : null
}
