import { useState, useEffect } from 'react'
import { useSearchParams, useNavigate } from 'react-router-dom'
import { api, act, useApi, Badge, useJob, Modal, Err, LANGS, LANG_NAME } from '../lib.jsx'
import NewProject from './NewProject.jsx'

const WPS = 2.6
const blankScene = () => ({ start_s: 0, end_s: 0, purpose: 'value', spoken: '', broll_queries: [], visual_direction: '', sfx: '' })

export default function Scripts() {
  const [sp] = useSearchParams()
  const nav = useNavigate()
  const list = useApi('/scripts')
  const integ = useApi('/integrations')
  const claudeOk = ['connected', 'configured_untested'].includes(integ.data?.find(i => i.key === 'anthropic')?.state)
  const [sel, setSel] = useState(null)
  const [draft, setDraft] = useState(null)
  const [dirty, setDirty] = useState(false)
  const [genOpen, setGenOpen] = useState(sp.get('new') === '1')
  const [manualOpen, setManualOpen] = useState(false)
  const [gen, setGen] = useState({ topic: '', notes: '', language: '' })
  const [man, setMan] = useState({ title: '', text: '', language: '' })
  const [proj, setProj] = useState(false)
  const job = useJob(() => list.reload())
  useEffect(() => { if (sp.get('job')) job.start(+sp.get('job')) }, [])
  useEffect(() => { if (list.data && !sel && list.data.length) pick(list.data[0]) }, [list.data])
  const pick = s => { setSel(s.id); setDraft(JSON.parse(JSON.stringify(s))); setDirty(false) }
  const cur = list.data?.find(s => s.id === sel)
  const d = draft?.data
  const upd = fn => { setDraft(x => { const y = JSON.parse(JSON.stringify(x)); fn(y.data, y); return y }); setDirty(true) }
  const spokenText = d ? (d.scenes || []).map(s => s.spoken || '').join(' ') : ''
  const zh = (spokenText.match(/[\u3400-\u9fff]/g) || []).length
  const words = zh + spokenText.replace(/[\u3000-\u303f\u3400-\u9fff\uff00-\uffef]/g, ' ').split(/\s+/).filter(Boolean).length
  const secs = zh / 4.2 + (words - zh) / WPS
  const prefsApi = useApi('/settings/preferences')
  const [dLo, dHi] = prefsApi.data?.default_duration_s || prefsApi.data?.value?.default_duration_s || [30, 50]
  const [checking, setChecking] = useState(false)
  const pickHook = k => upd(x => {
    const h = x.hooks[k], old = x.hooks[x.hook_choice ?? -1]
    x.scenes = x.scenes || []
    if (!x.scenes.length) x.scenes.push({ start_s: 0, end_s: 3, purpose: 'hook', spoken: '', broll_queries: [], visual_direction: '', sfx: '' })
    const first = x.scenes[0].spoken || ''
    x.scenes[0].spoken = old && first.startsWith(old.spoken) ? h.spoken + first.slice(old.spoken.length) : h.spoken
    x.hook_title = h.on_screen
    x.hook_choice = k
  })
  const g = d?.guidelines
  const check = async () => { if (dirty) await save(); setChecking(true); try { await act(() => api(`/scripts/${sel}/check`, { method: 'POST' }), 'Checked'); await list.reload() } finally { setChecking(false) } }
  useEffect(() => { if (cur && !dirty) setDraft(JSON.parse(JSON.stringify(cur))) }, [cur?.data?.guidelines])
  const save = async () => { await act(() => api('/scripts/' + sel, { method: 'PUT', body: { title: draft.title, data: draft.data } }), 'Saved (status reset to draft)'); setDirty(false); list.reload() }
  const approve = async () => { if (dirty) await save(); await act(() => api(`/scripts/${sel}/approve`, { method: 'POST' }), 'Script approved'); list.reload() }
  const forceApprove = async () => {
    if (!window.confirm('Force approve this script?\n\nThe platform guideline issues stay visible below, but they will no longer block approval or video production. TikTok, Instagram, Facebook, YouTube, Douyin or WeChat may still limit reach or remove the video. This is your own decision.')) return
    if (dirty) await save()
    await act(() => api(`/scripts/${sel}/approve?force=true`, { method: 'POST' }), 'Script force approved'); list.reload()
  }
  const blocked = g && !g.passed
  const forced = cur?.status === 'approved' && d?.force_approved
  const defLang = (prefsApi.data?.language === 'auto' ? 'english' : prefsApi.data?.language) || 'roman_urdu'
  const generate = async () => { const r = await act(() => api('/scripts/generate', { method: 'POST', body: { ...gen, language: gen.language || defLang } }), 'Writing script…'); setGenOpen(false); job.start(r.job_id) }
  const manual = async () => { const r = await act(() => api('/scripts', { method: 'POST', body: { ...man, language: man.language || defLang } }), 'Script saved'); setManualOpen(false); await list.reload(); setSel(null) }
  return <div className="page">
    <div className="head"><div><h1>Script <em>Studio</em></h1><p>{dLo}–{dHi} second scripts (Settings → duration) in your video language: hook, problem, value, payoff, CTA. Every script is checked against Douyin, WeChat Channels, TikTok, Instagram, Facebook and YouTube guidelines before approval; if it is blocked you can still Force approve it on your own decision.</p></div>
      <div className="row"><button className="btn" onClick={() => setManualOpen(true)}>Write manually</button>
        <button className="btn primary" disabled={!claudeOk || job.running} title={claudeOk ? '' : 'Add your Anthropic key in Integrations'} onClick={() => setGenOpen(true)}>{job.running ? 'Writing…' : 'Generate script'}</button></div></div>
    {!claudeOk && <div className="note" style={{ marginBottom: 14 }}>Claude is not connected, so scripts can't be generated yet. You can still write or paste scripts manually.</div>}
    <div className="grid" style={{ gridTemplateColumns: '280px 1fr' }}>
      <div className="card" style={{ padding: 8, alignSelf: 'start' }}>
        {(list.data || []).length === 0 && <div className="empty">No scripts yet.</div>}
        {(list.data || []).map(s => <div key={s.id} onClick={() => pick(s)} style={{ padding: 10, borderRadius: 10, cursor: 'pointer', background: sel === s.id ? 'var(--panel2)' : '' }}>
          <div style={{ fontWeight: 600 }}>{s.title}</div><div className="row small dim">#{s.id} <Badge s={s.status} /> {s.data?.estimated_duration_s}s · {s.source}{s.data?.language ? ' · ' + LANG_NAME[s.data.language] : ''}</div></div>)}
      </div>
      {d ? <div className="col">
        <div className="card">
          <div className="row between">
            <input style={{ fontSize: 18, fontWeight: 700, maxWidth: 560 }} value={draft.title} onChange={e => { setDraft({ ...draft, title: e.target.value }); setDirty(true) }} />
            <div className="row"><Badge s={cur?.status} /><span className={secs < dLo || secs > dHi ? 'badge warn' : 'badge ok'} title={`Target from Settings: ${dLo}-${dHi} s`}>{zh ? `${zh} characters` : `${words} words`} · ~{secs.toFixed(0)}s spoken</span>
              <button className="btn" disabled={!dirty} onClick={save}>Save</button>
              <button className="btn" disabled={checking} onClick={check}>{checking ? 'Checking…' : 'Check guidelines'}</button>
              {forced ? <span className="badge warn" title={'Approved by you on ' + new Date(d.force_approved.at).toLocaleString()}>force approved</span>
                : <><button className="btn green" onClick={approve}>Approve</button>
                  {blocked && <button className="btn danger" onClick={forceApprove} title="Approve on your own decision; the issues stay listed">Force approve</button>}</>}
              <button className="btn primary" onClick={() => setProj(true)}>Produce video</button></div>
          </div>
          {d.hooks?.length > 0 && <div style={{ marginTop: 12 }}>
            <b>Choose your hook</b> <span className="small dim">5 options built from proven patterns and the top competitor hooks in your research. The chosen one opens the video.</span>
            <div className="grid g3" style={{ marginTop: 8 }}>{d.hooks.map((h, k) => <div key={k} className="card" style={{ padding: 12, borderColor: d.hook_choice === k ? 'var(--gold)' : undefined, boxShadow: d.hook_choice === k ? '0 0 0 1px var(--gold)' : undefined }}>
              <div className="row between"><Badge>{h.pattern}</Badge>{d.hook_choice === k ? <Badge s="pass">in use</Badge> : <button className="btn sm" onClick={() => pickHook(k)}>Use this hook</button>}</div>
              <div style={{ fontWeight: 600, margin: '6px 0' }}>{h.spoken}</div>
              <div className="small">On screen: <b>{h.on_screen}</b></div>
              <div className="small muted" style={{ marginTop: 4 }}>{h.why}</div>
              {h.inspired_by && <div className="small dim" style={{ marginTop: 4 }}>Adapted from <a href={h.inspired_by.url} target="_blank">{(h.inspired_by.title || 'a top video').slice(0, 60)}</a>{h.inspired_by.views ? ` · ${Number(h.inspired_by.views).toLocaleString()} views` : ''}{h.inspired_by.outlier ? ` · beat its channel ${h.inspired_by.outlier}×` : ''}</div>}
            </div>)}</div></div>}
          <div className="note" style={{ marginTop: 12 }}>
            <div className="row between"><b>Platform guidelines (Douyin, WeChat Channels, TikTok, Instagram, Facebook, YouTube)</b>
              {g ? <Badge s={g.passed ? 'pass' : forced ? 'warn' : 'fail'}>{g.passed ? 'passed' : forced ? 'force approved by you' : g.checked ? 'fix before approval' : 'not checked'}</Badge> : <span className="small dim">checked when you approve</span>}</div>
            {g?.platforms && <div className="row small" style={{ gap: 8, marginTop: 6, flexWrap: 'wrap' }}>{Object.entries(g.platforms).map(([k, v]) => <span key={k}>{k} <Badge s={v === 'clear' ? 'pass' : v === 'blocked' ? 'fail' : 'warn'}>{v}</Badge></span>)}</div>}
            {g && !g.checked && <div className="small" style={{ marginTop: 6 }}>{(g.blocking || []).join('; ')}</div>}
            {(g?.issues || []).map((it, i) => <div key={i} className="small" style={{ marginTop: 8 }}><Badge s={it.severity === 'block' ? 'fail' : 'warn'}>{it.severity === 'block' ? 'must fix' : 'warning'}</Badge> <b>"{it.quote}"</b>: {it.problem}<div style={{ color: 'var(--gold2)' }}>Fix: {it.fix}</div></div>)}
          </div>
          <div className="grid g3" style={{ marginTop: 14 }}>
            <div><label>On-screen hook title</label><input value={d.hook_title || ''} onChange={e => upd(x => x.hook_title = e.target.value)} /></div>
            <div><label>Hook second line (gold italic)</label><input value={d.hook_subtitle || ''} onChange={e => upd(x => x.hook_subtitle = e.target.value)} /></div>
            <div><label>End-card keyword</label><input value={d.cta_keyword || ''} onChange={e => upd(x => x.cta_keyword = e.target.value)} /></div>
          </div>
          <div className="grid g2" style={{ marginTop: 10 }}>
            <div><label>CTA line (on screen)</label><input value={d.cta || ''} onChange={e => upd(x => x.cta = e.target.value)} /></div>
            <div><label>Keyword callouts (comma separated, as spoken)</label><input value={(d.keywords || []).join(', ')} onChange={e => upd(x => x.keywords = e.target.value.split(',').map(s => s.trim()).filter(Boolean))} /></div>
          </div>
          {d.hook_variations?.length > 0 && <div style={{ marginTop: 12 }}><label>Hook variations (click to use as first line)</label>
            {d.hook_variations.map((h, i) => <div key={i} className="row small" style={{ padding: '3px 0' }}><button className="btn sm" onClick={() => upd(x => { x.scenes[0].spoken = h })}>Use</button><span>{h}</span></div>)}</div>}
        </div>
        {(d.scenes || []).map((sc, i) => <div className="card" key={i}>
          <div className="row between" style={{ marginBottom: 8 }}>
            <div className="row"><Badge>{sc.purpose}</Badge><span className="dim small">{sc.start_s}–{sc.end_s}s planned · {sc.spoken.split(/\s+/).filter(Boolean).length} words</span></div>
            <div className="row"><select style={{ width: 110 }} value={sc.purpose} onChange={e => upd(x => x.scenes[i].purpose = e.target.value)}>{['hook', 'problem', 'value', 'payoff', 'cta'].map(p => <option key={p}>{p}</option>)}</select>
              <button className="btn sm danger" onClick={() => upd(x => x.scenes.splice(i, 1))}>Remove</button></div></div>
          <label>Spoken (Roman Urdu) — this is also the subtitle transcript</label>
          <textarea value={sc.spoken} onChange={e => upd(x => x.scenes[i].spoken = e.target.value)} style={{ fontSize: 15 }} />
          <div className="grid g3" style={{ marginTop: 8 }}>
            <div><label>B-roll queries</label><input value={(sc.broll_queries || []).join(', ')} onChange={e => upd(x => x.scenes[i].broll_queries = e.target.value.split(',').map(s => s.trim()).filter(Boolean))} /></div>
            <div><label>Visual direction</label><input value={sc.visual_direction || ''} onChange={e => upd(x => x.scenes[i].visual_direction = e.target.value)} /></div>
            <div><label>Sound effect</label><input value={sc.sfx || ''} onChange={e => upd(x => x.scenes[i].sfx = e.target.value)} /></div>
          </div></div>)}
        <button className="btn" onClick={() => upd(x => (x.scenes = x.scenes || []).push(blankScene()))}>+ Add scene</button>
        {d.fact_check_notes?.length > 0 && <div className="note"><b>Verify before publishing:</b><ul style={{ margin: '6px 0 0', paddingLeft: 18 }}>{d.fact_check_notes.map((n, i) => <li key={i}>{n}</li>)}</ul></div>}
      </div> : <div className="empty">Select or create a script.</div>}
    </div>
    {genOpen && <Modal title="Generate script with Claude" onClose={() => setGenOpen(false)}>
      <div className="field"><label>Language</label><select value={gen.language || defLang} onChange={e => setGen({ ...gen, language: e.target.value })}>{LANGS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></div>
      <div className="field"><label>Topic</label><textarea value={gen.topic} onChange={e => setGen({ ...gen, topic: e.target.value })} placeholder="e.g. Yiwu market mein pehli dafa sourcing karne walon ki 3 galtiyan" /></div>
      <div className="field"><label>Extra notes (facts to include, angle, offer)</label><textarea value={gen.notes} onChange={e => setGen({ ...gen, notes: e.target.value })} /></div>
      <div className="dim small" style={{ marginBottom: 10 }}>Tip: generate from an approved idea in Content Ideas to include research context.</div>
      <button className="btn primary" disabled={!gen.topic} onClick={generate}>Generate</button></Modal>}
    {manualOpen && <Modal title="Write script manually" onClose={() => setManualOpen(false)}>
      <div className="field"><label>Title</label><input value={man.title} onChange={e => setMan({ ...man, title: e.target.value })} /></div>
      <div className="field"><label>Language</label><select value={man.language || defLang} onChange={e => setMan({ ...man, language: e.target.value })}>{LANGS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></div>
      <div className="field"><label>Spoken script (each sentence becomes a scene)</label><textarea rows={10} value={man.text} onChange={e => setMan({ ...man, text: e.target.value })} /></div>
      <div className="dim small" style={{ marginBottom: 10 }}>{man.text.split(/\s+/).filter(Boolean).length} words · ~{(man.text.split(/\s+/).filter(Boolean).length / WPS).toFixed(0)}s</div>
      <button className="btn primary" disabled={!man.title || !man.text} onClick={manual}>Save script</button></Modal>}
    {proj && <NewProject preset={{ title: draft.title, topic: draft.title, script_id: String(sel), language: draft.data?.language || '' }} onClose={() => setProj(false)} onCreated={id => nav('/queue/' + id)} />}
  </div>
}
