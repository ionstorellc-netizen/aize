import { useState } from 'react'
import { api, act, Modal, useApi, CATEGORIES, LANGS } from '../lib.jsx'

export default function NewProject({ onClose, onCreated, preset = {} }) {
  const ideas = useApi('/ideas?status=approved')
  const scripts = useApi('/scripts')
  const runs = useApi('/research')
  const integ = useApi('/integrations')
  const styles = useApi('/styles')
  const avs = useApi('/avatars')
  const heygenOk = integ.data?.find(i => i.key === 'heygen')?.state === 'connected'
  const [f, setF] = useState({ title: '', topic: '', category: 'Amazon', avatar_mode: heygenOk ? 'heygen' : 'own_recording',
    idea_id: '', script_id: '', research_run_id: '', style_id: '', broll_source: '', language: '', avatar_key: '', ...preset })
  const prefs = useApi('/settings/preferences')
  const pickedLang = f.language || (scripts.data || []).find(s => String(s.id) === String(f.script_id))?.data?.language
    || (ideas.data || []).find(i => String(i.id) === String(f.idea_id))?.data?.language
    || (prefs.data?.language === 'auto' ? 'english' : prefs.data?.language) || 'roman_urdu'
  const [file, setFile] = useState(null)
  const [busy, setBusy] = useState(false)
  const set = (k, v) => setF(x => ({ ...x, [k]: v }))
  const submit = async () => {
    setBusy(true)
    try {
      const body = { ...f, idea_id: f.idea_id ? +f.idea_id : null, script_id: f.script_id ? +f.script_id : null,
        research_run_id: f.research_run_id ? +f.research_run_id : null, style_id: f.style_id || null, broll_source: f.broll_source || null, language: pickedLang, avatar_key: f.avatar_mode === 'heygen' && f.avatar_key ? f.avatar_key : null, title: f.title || f.topic || 'Untitled video', auto_start: !file }
      const { id } = await act(() => api('/projects', { method: 'POST', body }), 'Project created')
      if (file) {
        const fd = new FormData(); fd.append('file', file)
        await act(() => api(`/projects/${id}/recording`, { method: 'POST', body: fd }), 'Recording uploaded')
        await api(`/projects/${id}/start`, { method: 'POST' })
      }
      onCreated(id)
    } finally { setBusy(false) }
  }
  return <Modal title="Start new video project" onClose={onClose}>
    <div className="field"><label>Title</label><input value={f.title} onChange={e => set('title', e.target.value)} placeholder="e.g. Yiwu market: 3 mistakes new sellers make" /></div>
    <div className="field"><label>Topic or request (leave empty and pick an approved idea, or run research first)</label>
      <textarea value={f.topic} onChange={e => set('topic', e.target.value)} placeholder="What should this video teach?" /></div>
    <div className="field"><label>Language (script, voice, subtitles and every step of this video)</label><select value={pickedLang} onChange={e => set('language', e.target.value)}>{LANGS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></div>
    <div className="grid g2">
      <div className="field"><label>Category</label><select value={f.category} onChange={e => set('category', e.target.value)}>{CATEGORIES.map(c => <option key={c}>{c}</option>)}</select></div>
      <div className="field"><label>Presenter source</label><select value={f.avatar_mode} onChange={e => set('avatar_mode', e.target.value)}>
        <option value="heygen">AI avatar (HeyGen Digital Twin){heygenOk ? '' : ' — not connected'}</option>
        <option value="own_recording">My own recording (upload a take)</option></select></div>
    </div>
    {f.avatar_mode === 'heygen' && (avs.data?.items || []).length > 0 && <div className="field"><label>Which avatar presents this video</label>
      <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>{avs.data.items.map(a => { const on = (f.avatar_key || avs.data.default) === a.id
        return <div key={a.id} className="card" onClick={() => set('avatar_key', a.id)} style={{ padding: 6, width: 96, cursor: 'pointer', outline: on ? '2px solid var(--gold, #c9a24a)' : 'none' }}>
          {a.preview ? <img src={a.preview} style={{ width: '100%', aspectRatio: '3/4', objectFit: 'cover', borderRadius: 6 }} /> : null}
          <div className="small"><b>{a.name}</b>{avs.data.default === a.id ? <span className="dim"> (default)</span> : null}</div></div> })}</div>
      <div className="small dim">Add more avatars in Settings → My AI avatars.</div></div>}
    <div className="grid g2">
      <div className="field"><label>Approved idea (optional)</label><select value={f.idea_id} onChange={e => set('idea_id', e.target.value)}>
        <option value="">—</option>{(ideas.data || []).map(i => <option key={i.id} value={i.id}>{i.title}</option>)}</select></div>
      <div className="field"><label>Existing script (optional)</label><select value={f.script_id} onChange={e => set('script_id', e.target.value)}>
        <option value="">{f.avatar_mode === 'own_recording' && file ? '— none: edit my video as recorded' : '— generate a new one'}</option>{(scripts.data || []).map(s => <option key={s.id} value={s.id}>#{s.id} {s.title} ({s.status})</option>)}</select></div>
    </div>
    <div className="field"><label>Research run (optional)</label><select value={f.research_run_id} onChange={e => set('research_run_id', e.target.value)}>
      <option value="">— run research automatically if YouTube is connected</option>{(runs.data || []).filter(r => r.status === 'done').map(r => <option key={r.id} value={r.id}>#{r.id} {r.query || r.categories.join(', ')}</option>)}</select></div>
    <div className="grid g2">
    <div className="field"><label>Editing reference</label><select value={f.style_id} onChange={e => set('style_id', e.target.value)}>
      <option value="">Ask me before editing</option>{(styles.data || []).filter(s => s.status === 'ready').map(s => <option key={s.id} value={s.id}>{s.name}{s.is_default ? ' (default)' : ''}</option>)}</select></div>
    <div className="field"><label>B-roll from</label><select value={f.broll_source} onChange={e => set('broll_source', e.target.value)}>
      <option value="">Ask me before editing</option><option value="mix">My clips + stock</option><option value="mine">Only my clips</option><option value="stock">Only stock (Pexels / Pixabay)</option></select></div>
    </div>
    {f.avatar_mode === 'own_recording' && <div className="field"><label>Your video (already recorded? upload it here and the studio edits it as it is: no research or script steps)</label>
      <input type="file" accept="video/*" onChange={e => setFile(e.target.files[0])} /></div>}
    <div className="row" style={{ justifyContent: 'flex-end', marginTop: 8 }}>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || !(f.title || f.topic || f.idea_id)} onClick={submit}>{busy ? 'Working…' : 'Create and start'}</button>
    </div>
  </Modal>
}
