import { useState } from 'react'
import { api, act, useApi, Badge, toast } from '../lib.jsx'

const MOODS = [['energetic', 'Energetic'], ['upbeat', 'Upbeat / positive'], ['chill', 'Calm / chill'], ['emotional', 'Emotional / inspiring'], ['dramatic', 'Dramatic / suspense'], ['chinese', 'Chinese / Asian']]

export default function Library() {
  const [kind, setKind] = useState('mine')
  const list = useApi(kind === 'mine' ? '/assets?kind=broll,image&mine=true' : '/assets?kind=' + kind, [kind])
  const integ = useApi('/integrations')
  const pexOk = (integ.data || []).some(i => ['pexels', 'pixabay'].includes(i.key) && ['connected', 'configured_untested'].includes(i.state))
  const [up, setUp] = useState({ kind: 'broll', tags: '', license: 'Own footage' })
  const [busy, setBusy] = useState(false)
  const [q, setQ] = useState('')
  const [results, setResults] = useState([])
  const upload = async e => {
    const files = [...e.target.files]; if (!files.length) return
    setBusy(true)
    try {
      for (const f of files) { const fd = new FormData(); fd.append('file', f); fd.append('kind', up.kind); fd.append('tags', up.tags); fd.append('license', up.license); if (up.kind === 'music') fd.append('mood', up.mood || ''); await act(() => api('/assets', { method: 'POST', body: fd })) }
      list.reload()
    } finally { setBusy(false); e.target.value = '' }
  }
  const search = async () => setResults(await act(() => api('/stock/search?q=' + encodeURIComponent(q))))
  const imp = async it => { await act(() => api('/stock/import', { method: 'POST', body: { item: it } }), 'Imported into your library'); list.reload() }
  return <div className="page">
    <div className="head"><div><h1>B-Roll <em>Library</em></h1><p>Upload clips you filmed yourself (markets, factories, warehouse, your desk, products). Claude looks at each clip and writes what it shows, so the editor can match it to what you say. Before each edit you choose: only your clips, only stock, or a mix.</p></div>
      <button className="btn" onClick={async () => { const r = await act(() => api('/assets/describe-missing', { method: 'POST' })); toast(`Describing ${r.queued} clip(s)`) }}>Describe my clips again</button></div>
    <div className="grid g2" style={{ marginBottom: 16 }}>
      <div className="card"><h2>Upload media</h2>
        <div className="grid g3"><div><label>Type</label><select value={up.kind} onChange={e => { const k = e.target.value; setUp({ ...up, kind: k, license: k === 'music' ? 'Royalty-free (Pixabay Music)' : up.license === 'Royalty-free (Pixabay Music)' ? 'Own footage' : up.license }) }}><option value="broll">B-roll video</option><option value="image">Image / screenshot</option><option value="music">Music (royalty-free)</option></select></div>
          <div><label>Tags</label><input value={up.tags} onChange={e => setUp({ ...up, tags: e.target.value })} placeholder="factory, packaging" /></div>
          <div><label>License / source</label><input value={up.license} onChange={e => setUp({ ...up, license: e.target.value })} /></div></div>
        {up.kind === 'music' && <div className="grid g2" style={{ marginTop: 8 }}><div><label>Mood</label><select value={up.mood || ''} onChange={e => setUp({ ...up, mood: e.target.value })}>
          <option value="">Detect automatically</option>{MOODS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></div>
          <div className="small dim" style={{ alignSelf: 'end' }}>The studio picks the best-fitting track from your Music for every video. Only upload royalty-free music (Pixabay Music, YouTube Audio Library) and write where it came from in the licence box.</div></div>}
        <input type="file" multiple accept="video/*,image/*,audio/*" style={{ marginTop: 10 }} disabled={busy} onChange={upload} />
        {busy && <div className="small muted">Uploading…</div>}
      </div>
      <div className="card"><h2>Stock footage search <Badge s={pexOk ? 'ok' : 'not_configured'}>{pexOk ? 'available' : 'add a Pixabay key in Integrations'}</Badge></h2>
        <div className="row"><input value={q} onChange={e => setQ(e.target.value)} onKeyDown={e => e.key === 'Enter' && search()} placeholder="amazon warehouse, china factory…" style={{ flex: 1, width: 'auto' }} /><button className="btn" disabled={!pexOk || !q} onClick={search}>Search</button></div>
        {results.length > 0 && <div className="grid g4" style={{ marginTop: 10 }}>{results.map(r => <div key={r.provider + r.id}><a href={r.url} target="_blank" className="small">{r.author}</a><div className="small dim">{r.provider} · {r.width}x{r.height} · {r.duration}s</div><button className="btn sm" onClick={() => imp(r)}>Import</button></div>)}</div>}
      </div>
    </div>
    <div className="tabs">{[['mine', 'My clips'], ['broll,image', 'All footage (incl. downloaded stock)'], ['music', 'Music'], ['avatar', 'Recordings'], ['render', 'Renders']].map(([k, l]) => <button key={k} className={kind === k ? 'on' : ''} onClick={() => setKind(k)}>{l}</button>)}</div>
    {(list.data || []).length === 0 ? <div className="empty">Nothing here yet.</div> :
      <div className="grid g4">{list.data.map(a => <div className="card" key={a.id} style={{ padding: 10 }}>
        {a.kind === 'image' ? <img src={a.url} style={{ width: '100%', borderRadius: 8, aspectRatio: '16/10', objectFit: 'cover' }} /> :
          a.kind === 'music' ? <audio src={a.url} controls style={{ width: '100%' }} /> :
            <video src={a.url} muted preload="metadata" style={{ width: '100%', aspectRatio: '16/10', objectFit: 'cover' }} onMouseOver={e => e.target.play()} onMouseOut={e => e.target.pause()} />}
        <input defaultValue={a.name} style={{ marginTop: 6 }} onBlur={e => e.target.value !== a.name && api('/assets/' + a.id, { method: 'PATCH', body: { name: e.target.value } })} />
        <input defaultValue={(a.tags || []).join(', ')} placeholder="tags" style={{ marginTop: 6 }} onBlur={e => api('/assets/' + a.id, { method: 'PATCH', body: { tags: e.target.value.split(',').map(t => t.trim()).filter(Boolean) } })} />
        <div className="row between small" style={{ marginTop: 6 }}><span className="dim">{a.source}{a.duration ? ` · ${a.duration.toFixed(1)}s` : ''}</span>
          {a.source_url ? <a href={a.source_url} target="_blank">source</a> : null}
          <button className="btn sm danger" onClick={async () => { await api('/assets/' + a.id, { method: 'DELETE' }); list.reload() }}>Delete</button></div>
        <div className="small dim">{a.license}</div>
        {a.kind === 'music' && (a.mood || a.bpm) && <div className="small muted">{MOODS.find(m => m[0] === a.mood)?.[1] || a.mood}{a.bpm ? ` · ${a.bpm} BPM` : ''} (add a mood word to the tags to change it)</div>}
        {a.description && <div className="small muted" style={{ marginTop: 4 }}>{a.description}</div>}
      </div>)}</div>}
  </div>
}
