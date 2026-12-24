/** What the end of a recording does, from the dictation settings: add the audio to the draft (attach), send the whole
 *  message with the audio (send), put the transcript in the box (draft), or send the whole message with the transcript (text). */
export type VoiceEnd = 'attach' | 'send' | 'draft' | 'text'

export function voiceEnd(asMessage: boolean, s: { send_recording?: boolean; auto_send?: boolean } | undefined): VoiceEnd {
  if (asMessage) return s?.send_recording === true ? 'send' : 'attach'
  return s?.auto_send === true ? 'text' : 'draft'
}

/** The end that sends everything in the box (text, files, the recording). */
export const sendsAll = (e: VoiceEnd) => e === 'send' || e === 'text'
