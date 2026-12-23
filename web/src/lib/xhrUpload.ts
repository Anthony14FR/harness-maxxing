import { networkError, signOutIfAuthRequired } from './api'

/** One file POSTed as `file` in a form, with its progress (XHR: fetch has no upload progress), the session cookie and
 *  the CSRF header as api.ts sends them. Resolves to the status and the JSON answer (undefined when not JSON); a
 *  network failure rejects with networkError(), an abort with an AbortError. The adapters decide what an error is. */
export function xhrUpload(url: string, file: File, opts: { accept?: string; onProgress?: (loaded: number, total: number) => void; signal?: AbortSignal } = {}) {
  return new Promise<{ status: number; statusText: string; data: unknown }>((resolve, reject) => {
    const { onProgress, signal } = opts
    const xhr = new XMLHttpRequest()
    xhr.open('POST', url)
    xhr.setRequestHeader('X-Maxxing', '1')
    if (opts.accept) xhr.setRequestHeader('Accept', opts.accept)
    xhr.withCredentials = true
    if (onProgress) xhr.upload.onprogress = (e) => onProgress(e.loaded, e.lengthComputable && e.total ? e.total : file.size)
    const abort = () => xhr.abort()
    const done = () => signal?.removeEventListener('abort', abort)
    xhr.onload = () => {
      done()
      let data: unknown
      try {
        data = JSON.parse(xhr.responseText)
      } catch {
        data = undefined
      }
      signOutIfAuthRequired(xhr.status, data)
      resolve({ status: xhr.status, statusText: xhr.statusText, data })
    }
    xhr.onerror = () => {
      done()
      reject(networkError())
    }
    xhr.onabort = () => {
      done()
      reject(new DOMException('Aborted', 'AbortError'))
    }
    if (signal?.aborted) return xhr.abort()
    signal?.addEventListener('abort', abort, { once: true })
    const fd = new FormData()
    fd.append('file', file, file.name)
    xhr.send(fd)
  })
}
