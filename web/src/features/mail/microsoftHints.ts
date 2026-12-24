/** Which explanations the Microsoft sign-in of the mailbox dialog shows. "No longer accepts a password" is true of a
 * personal mailbox only: a work (Microsoft 365) one may still take it when its admin left IMAP passwords on, said
 * next to the choice of using one instead. */
export function microsoftHints(o: { again?: boolean; personal: boolean; editing: boolean; byPassword: boolean }) {
  return {
    desc: !o.again && o.personal,
    passwordNote: !o.editing && !o.personal && !o.byPassword,
  }
}
