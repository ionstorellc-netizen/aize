import { useState, useEffect } from 'react'
import { api, act, useApi, StyleCard, Modal } from '../lib.jsx'

const get = (o, p) => p.split('.').reduce((a, k) => a?.[k], o)
const setp = (o, p, v) => { const ks = p.split('.'); let x = o; ks.slice(0, -1).forEach(k => { x[k] = x[k] ?? {}; x = x[k] }); x[ks.at(-1)] = v }
const FONTS = ['Playfair Display', 'Instrument Serif', 'Inter Black', 'Inter ExtraBold', 'Inter Medium', 'Poppins ExtraBold', 'Poppins SemiBold', 'Anton', 'Bebas Neue']

const FIELDS = [
  ['Matching', [['match', 'Follow the reference timeline (B-roll, titles, re-frames at the same moments)', 'match'], ['broll.card_motion', 'Card entry motion', 'sel:cut,pop_in,slide_in'], ['broll.full_motion', 'Full-screen B-roll motion', 'sel:static,slow_zoom']]],
  ['Pacing', [['pacing.remove_pauses_longer_than', 'Remove pauses longer than (s)', 'n'], ['pacing.keep_padding', 'Breath padding kept (s)', 'n'], ['pacing.angle_change_every_s', 'Re-frame every (min,max s)', 'arr']]],
  ['Camera', [['camera.framing_pattern', 'Framing pattern', 'arr'], ['camera.framings', 'Framings (JSON)', 'json']]],
  ['Subtitles', [['subtitles.enabled', 'Show captions', 'b'], ['fonts.subtitle', 'Caption font', 'font'], ['subtitles.font_size', 'Font size', 'n'], ['subtitles.max_words_per_line', 'Max words per caption', 'n'], ['subtitles.max_chars_per_line', 'Max characters', 'n'], ['subtitles.position_y_ratio', 'Vertical position (0 top – 1 bottom)', 'n'],
    ['subtitles.box', 'Box behind text', 'b'], ['subtitles.box_color', 'Box colour', 'c'], ['subtitles.outline_px', 'Outline width (when no box)', 'n'], ['subtitles.outline_color', 'Outline colour', 'c'], ['subtitles.text_color', 'Spoken word colour', 'c'], ['subtitles.active_word_color', 'Active word colour', 'c'], ['subtitles.upcoming_word_color', 'Upcoming word colour', 'c'], ['subtitles.uppercase', 'Uppercase', 'b']]],
  ['Titles', [['titles.enabled', 'Show hook title and keyword callouts', 'b'], ['fonts.title_serif', 'Hook title font', 'font'], ['fonts.title_sans', 'Keyword font', 'font'], ['titles.keyword_bar', 'Colour bar behind keywords', 'b'], ['titles.uppercase', 'Uppercase', 'b'], ['titles.hook_font_size', 'Hook size', 'n'], ['titles.keyword_font_size', 'Keyword size', 'n'], ['titles.position_y_ratio', 'Keyword vertical position', 'n'], ['titles.duration_s', 'Hook duration (s)', 'n']]],
  ['B-roll', [['broll.coverage_target', 'Share of screen time (0–1)', 'n'], ['broll.card_ratio', 'Share as floating cards (0–1)', 'n'], ['broll.min_len_s', 'Min clip length (s)', 'n'], ['broll.max_len_s', 'Max clip length (s)', 'n'], ['broll.gap_s', 'Gap between clips (min,max s)', 'arr'], ['broll.card.width_ratio', 'Card width (0–1)', 'n'], ['broll.card.y_ratio', 'Card top position', 'n'], ['broll.card.corner_radius', 'Card corner radius', 'n'], ['broll.card.border_px', 'Card border width', 'n'], ['broll.card.border_color', 'Card border colour', 'c']]],
  ['Palette & grade', [['palette.primary', 'Brand colour (bars, cards)', 'c'], ['palette.cream', 'Title text colour', 'c'], ['palette.gold', 'Accent colour', 'c'], ['grade.contrast', 'Contrast', 'n'], ['grade.saturation', 'Saturation', 'n'], ['grade.warmth', 'Warmth', 'n'], ['grade.vignette', 'Vignette', 'n']]],
  ['Audio & CTA', [['audio.voice_target_lufs', 'Voice loudness (LUFS)', 'n'], ['audio.voice_true_peak_db', 'Voice true peak (dB)', 'n'], ['audio.music_db', 'Music level (dB)', 'n'], ['audio.sfx_db', 'SFX level (dB)', 'n'], ['audio.duck_music_during_speech', 'Duck music under speech', 'b'], ['cta.duration_s', 'CTA duration (s)', 'n'], ['cta.end_fade_s', 'End fade (s)', 'n']]],
]

function Upload({ onDone }) {
  const [name, setName] = useState('')
  const [file, setFile] = useState(null)
  const [busy, setBusy] = useState(false)
  const go = async () => {
    setBusy(true)
    try { const fd = new FormData(); fd.append('file', file); fd.append('name', name); await act(() => api('/styles', { method: 'POST', body: fd }), 'Uploaded. The studio is measuring its editing style now.'); setName(''); setFile(null); onDone() }
    finally { setBusy(false) }
  }
  return <div className="card"><h2>Add a reference video</h2>
    <p className="small muted" style={{ marginBottom: 10 }}>Upload any short video whose editing you like. The studio measures its cut rhythm, pauses, captions, titles, B-roll timing and colour, and saves it as a style you can pick for any video.</p>
    <div className="field"><label>Name (e.g. "Bold yellow captions")</label><input value={name} onChange={e => setName(e.target.value)} /></div>
    <div className="field"><label>Video file</label><input type="file" accept="video/*" onChange={e => setFile(e.target.files[0])} /></div>
    <button className="btn primary" disabled={!file || busy} onClick={go}>{busy ? 'Uploading…' : 'Upload and analyse'}</button>
  </div>
}

function Editor({ id, onClose, onSaved }) {
  const st = useApi('/styles/' + id, [id])
  const [s, setS] = useState(null)
  const [name, setName] = useState('')
  const [raw, setRaw] = useState(false)
  const [rawText, setRawText] = useState('')
  useEffect(() => { if (st.data) { setS(st.data.profile); setName(st.data.name); setRawText(JSON.stringify(st.data.profile, null, 2)) } }, [st.data])
  if (!s) return <Modal title="Loading…" onClose={onClose}><div className="muted">Loading…</div></Modal>
  const upd = (p, v) => setS(x => { const y = structuredClone(x); setp(y, p, v); return y })
  const save = async () => { await act(() => api('/styles/' + id, { method: 'PUT', body: { name, profile: raw ? JSON.parse(rawText) : s } }), 'Style saved. New edits use it.'); onSaved() }
  return <Modal wide title={'Fine-tune: ' + name} onClose={onClose}>
    <div className="row between" style={{ marginBottom: 10 }}>
      <input value={name} onChange={e => setName(e.target.value)} style={{ maxWidth: 320 }} disabled={id === 'default'} />
      <div className="row"><button className="btn" onClick={() => setRaw(!raw)}>{raw ? 'Form view' : 'JSON view'}</button><button className="btn primary" onClick={save}>Save style</button></div></div>
    <p className="small muted" style={{ marginBottom: 10 }}>{st.data.summary}</p>
    {raw ? <textarea style={{ minHeight: 560, width: '100%', fontFamily: 'ui-monospace, monospace', fontSize: 12 }} value={rawText} onChange={e => setRawText(e.target.value)} /> :
      <div className="grid g2">{FIELDS.map(([title, fs]) => <div className="card" key={title}><h2>{title}</h2>
        {fs.map(([p, l, t]) => { const v = get(s, p); return <div className="field" key={p}><label>{l}</label>
          {t === 'n' ? <input type="number" step="any" value={v ?? ''} onChange={e => upd(p, +e.target.value)} /> :
            t === 'b' ? <input type="checkbox" style={{ width: 'auto' }} checked={v ?? true} onChange={e => upd(p, e.target.checked)} /> :
              t === 'match' ? <input type="checkbox" style={{ width: 'auto' }} disabled={!s.timeline} checked={v === 'timeline'} onChange={e => upd(p, e.target.checked ? 'timeline' : 'rules')} /> :
              t.startsWith('sel:') ? <select value={v || ''} onChange={e => upd(p, e.target.value)}>{t.slice(4).split(',').map(o => <option key={o}>{o}</option>)}</select> :
              t === 'font' ? <select value={v || ''} onChange={e => upd(p, e.target.value)}>{FONTS.map(f => <option key={f}>{f}</option>)}</select> :
                t === 'c' ? <div className="row"><input type="color" style={{ width: 44, padding: 2 }} value={v || '#000000'} onChange={e => upd(p, e.target.value)} /><input value={v || ''} onChange={e => upd(p, e.target.value)} style={{ width: 110 }} /></div> :
                  t === 'arr' ? <input value={(v || []).join(', ')} onChange={e => upd(p, e.target.value.split(',').map(x => isNaN(+x) || x.trim() === '' ? x.trim() : +x))} /> :
                    <textarea value={JSON.stringify(v)} onChange={e => { try { upd(p, JSON.parse(e.target.value)) } catch { } }} />}</div> })}</div>)}</div>}
  </Modal>
}

export default function Templates() {
  const list = useApi('/styles', [], 0)
  const prefs = useApi('/settings/preferences')
  const [edit, setEdit] = useState(null)
  const analysing = (list.data || []).some(s => s.status !== 'ready' && s.status !== 'failed')
  useEffect(() => { if (!analysing) return; const t = setInterval(list.reload, 3000); return () => clearInterval(t) }, [analysing])
  const ask = prefs.data?.ask_style_each_video ?? true
  const setAsk = async v => { await act(() => api('/settings/preferences', { method: 'PUT', body: { value: { ...prefs.data, ask_style_each_video: v } } }), v ? 'The studio will ask before each edit' : 'The default reference will be used automatically'); prefs.reload() }
  return <div className="page">
    <div className="head"><div><h1>Editing <em>References</em></h1><p>Your library of reference videos. Each one becomes an editing style: pacing, framing, captions, titles, B-roll timing and colour. Before a video is edited, the studio asks which one to copy.</p></div></div>
    <div className="grid" style={{ gridTemplateColumns: '340px 1fr', alignItems: 'start' }}>
      <div className="col">
        <Upload onDone={list.reload} />
        <div className="card"><h2>When a video is edited</h2>
          <label className="row" style={{ gap: 8, margin: 0 }}><input type="checkbox" style={{ width: 'auto' }} checked={ask} onChange={e => setAsk(e.target.checked)} /> Ask me which reference to use</label>
          <p className="small muted" style={{ marginTop: 8 }}>When this is off, the reference marked default is used. You can always change a finished video's reference from the Production Queue.</p>
        </div>
        <div className="note small">The studio copies the editing (rhythm, captions, titles, layout, colour). B-roll clips themselves come fresh from Pexels, Pixabay or your library for each topic, so they will be similar in type and timing but not the same clips.</div>
      </div>
      <div className="grid g2" style={{ alignItems: 'start' }}>
        {(list.data || []).map(s => <StyleCard key={s.id} s={s}>
          <div className="row" style={{ flexWrap: 'wrap', gap: 6, marginTop: 4 }}>
            {s.status === 'ready' && <button className="btn sm" onClick={() => setEdit(s.id)}>Fine-tune</button>}
            {s.status === 'ready' && !s.is_default && <button className="btn sm" onClick={async () => { await act(() => api(`/styles/${s.id}/default`, { method: 'POST' }), 'Default reference changed'); list.reload() }}>Make default</button>}
            {!s.builtin && (s.status === 'ready' || s.status === 'failed') && <button className="btn sm" onClick={async () => { await act(() => api(`/styles/${s.id}/reanalyze`, { method: 'POST' }), 'Analysing again'); list.reload() }}>Re-analyse</button>}
            {!s.builtin && <button className="btn sm danger" onClick={async () => { if (confirm(`Delete the reference "${s.name}"?`)) { await api('/styles/' + s.id, { method: 'DELETE' }); list.reload() } }}>Delete</button>}
          </div></StyleCard>)}
      </div>
    </div>
    {edit && <Editor id={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); list.reload() }} />}
  </div>
}
