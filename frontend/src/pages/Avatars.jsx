import { useState } from 'react'
import { api, act, useApi } from '../lib.jsx'

// Your saved AI avatars (your own HeyGen looks, each with a voice). Pick one per video in New project.
export default function AvatarsCard() {
  const saved = useApi('/avatars')
  const [hg, setHg] = useState(null)
  const [loading, setLoading] = useState(false)
  const [form, setForm] = useState({ name: '', look_id: '', voice_id: '', preview: '' })
  const load = async () => { setLoading(true); try { setHg(await act(() => api('/avatars/heygen'))) } finally { setLoading(false) } }
  const add = async () => {
    await act(() => api('/avatars', { method: 'POST', body: form }), 'Avatar saved')
    setForm({ name: '', look_id: '', voice_id: '', preview: '' }); saved.reload()
  }
  const patch = async (id, body) => { await act(() => api('/avatars/' + id, { method: 'PATCH', body })); saved.reload() }
  const del = async id => { await act(() => api('/avatars/' + id, { method: 'DELETE' }), 'Removed from the studio (your HeyGen account is not changed)'); saved.reload() }
  const items = saved.data?.items || []
  const look = (hg?.looks || []).find(l => l.look_id === form.look_id)
  return <div className="card" style={{ gridColumn: 'span 2' }}>
    <div className="row between"><h2>My AI avatars</h2><button className="btn" disabled={loading} onClick={load}>{loading ? 'Loading…' : 'Load my avatars from HeyGen'}</button></div>
    <div className="small dim" style={{ marginBottom: 10 }}>Save several of your own HeyGen avatars (each with its voice) and choose one for each video in New project. Only your own avatars are listed, never HeyGen's stock presenters. Loading the list is free; HeyGen only charges when a video is made.</div>
    {items.length === 0 ? <div className="empty">No avatars saved yet.</div> :
      <div className="grid g4">{items.map(a => <div className="card" key={a.id} style={{ padding: 10 }}>
        {a.preview ? <img src={a.preview} style={{ width: '100%', aspectRatio: '3/4', objectFit: 'cover', borderRadius: 8 }} /> : <div className="empty" style={{ aspectRatio: '3/4' }}>No preview</div>}
        <input defaultValue={a.name} style={{ marginTop: 6 }} onBlur={e => e.target.value !== a.name && patch(a.id, { name: e.target.value })} />
        <div className="small dim" style={{ marginTop: 4 }}>Look {a.look_id?.slice(0, 8)}… · voice {a.voice_id?.slice(0, 8)}…</div>
        <div className="row between" style={{ marginTop: 6 }}>
          {saved.data.default === a.id ? <span className="badge ok">default</span> : <button className="btn sm" onClick={() => patch(a.id, { make_default: true })}>Make default</button>}
          <button className="btn sm danger" onClick={() => del(a.id)}>Remove</button></div>
      </div>)}</div>}
    <h3 style={{ margin: '16px 0 8px' }}>Add an avatar</h3>
    {hg && hg.looks.length === 0 && <div className="small muted">No avatars of your own were found in your HeyGen account. Create your Digital Twin or photo avatar on heygen.com first.</div>}
    {hg && hg.looks.length > 0 && <div className="grid g4" style={{ marginBottom: 10 }}>{hg.looks.map(l =>
      <div key={l.look_id} className="card" style={{ padding: 8, cursor: 'pointer', outline: form.look_id === l.look_id ? '2px solid var(--gold, #c9a24a)' : 'none' }}
        onClick={() => setForm(f => ({ ...f, look_id: l.look_id, preview: l.preview, name: f.name || l.name, voice_id: f.voice_id || l.default_voice_id || '' }))}>
        {l.preview && <img src={l.preview} style={{ width: '100%', aspectRatio: '3/4', objectFit: 'cover', borderRadius: 6 }} />}
        <div className="small"><b>{l.name || 'Unnamed look'}</b></div>
        <div className="small dim">{l.type.replace('_', ' ')}{l.status && l.status !== 'completed' ? ' · ' + l.status : ''}{l.engine_ok ? '' : ' · not for your engine'}</div>
      </div>)}</div>}
    <div className="grid g3">
      <div><label>Name</label><input value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} placeholder="e.g. Office look, Market look" /></div>
      <div><label>Avatar look ID</label><input value={form.look_id} onChange={e => setForm({ ...form, look_id: e.target.value })} placeholder="pick above or paste" /></div>
      <div><label>Voice</label>{hg?.voices?.length ? <select value={form.voice_id} onChange={e => setForm({ ...form, voice_id: e.target.value })}>
        <option value="">Choose a voice</option>{hg.voices.map(v => <option key={v.voice_id} value={v.voice_id}>{v.name}{v.language ? ' (' + v.language + ')' : ''}</option>)}</select>
        : <input value={form.voice_id} onChange={e => setForm({ ...form, voice_id: e.target.value })} placeholder="voice ID" />}</div>
    </div>
    {look && !look.engine_ok && <div className="small muted" style={{ marginTop: 6 }}>This look doesn't support your avatar engine in Settings ({look.engines.join(', ')}).</div>}
    <button className="btn primary" style={{ marginTop: 10 }} disabled={!form.look_id || !form.voice_id} onClick={add}>Save avatar</button>
  </div>
}
