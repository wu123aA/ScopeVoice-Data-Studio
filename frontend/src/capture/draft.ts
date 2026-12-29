import type { Take } from './audio'

export type Draft = Take & {
  key: string
  assignment: string
  upload: string
  recording: string
  number: number
  recorded: string
  auto?: boolean
}

function run<T>(mode: IDBTransactionMode, op:(store:IDBObjectStore) => IDBRequest<T>) {
  return new Promise<T>((resolve,reject) => {
    const req = indexedDB.open('scopevoice-capture', 1)
    req.onupgradeneeded = () => req.result.createObjectStore('drafts', {keyPath:'key'})
    req.onerror = () => reject(req.error)
    req.onblocked = () => reject(Error('本地缓存被占用。'))
    req.onsuccess = () => {
      const db = req.result
      try {
        const tx = db.transaction('drafts', mode)
        const action = op(tx.objectStore('drafts'))
        tx.oncomplete = () => resolve(action.result)
        tx.onabort = () => reject(tx.error)
        tx.onerror = () => reject(tx.error)
      } catch (e) { reject(e) }
      finally { db.close() }
    }
  })
}
export const storeDraft = (d: Draft) => run('readwrite', store => store.add(d))
// If another tab has already committed this draft and replaced it, keep that tab's file.
export const discardDraft = (d:Draft) => run('readwrite', store => {
  const current = store.get(d.key)
  current.onsuccess = () => {
    if (current.result?.recording === d.recording) store.delete(d.key)
  }
  return current
})

export async function findDrafts(prefix:string, assignments:string[]) {
  if (!assignments.length) return []
  const allowed = new Set(assignments)
  const drafts = await run<Draft[]>('readonly', store => store.getAll(IDBKeyRange.bound(prefix, prefix + '\uffff')))
  return drafts.filter(d=>allowed.has(d.assignment) && d.key===prefix+d.assignment).sort((a,b)=>a.recorded.localeCompare(b.recorded))
}

