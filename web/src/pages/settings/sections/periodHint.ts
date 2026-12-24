/** The note beside the period bar when no range is picked ("All"): the text key, or null when it would promise more than
 *  there is. The local gateway keeps 31 days at most, and its own hint above says so. */
export const allPeriodHint = (limited: boolean): 'stats.period.allHint' | null => (limited ? null : 'stats.period.allHint')
