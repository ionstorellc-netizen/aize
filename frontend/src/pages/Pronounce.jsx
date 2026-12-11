import { useState } from 'react'
import { api, act } from '../lib.jsx'

export const VOICE_MODES = [
  ['hindi', 'Hindi letters (recommended)', 'The avatar reads a Hindi-letter copy of your Roman Urdu with the Urdu sounds marked (ज़, ख़, ग़, फ़, क़). HeyGen\'s voice understands Hindi, and spoken Urdu sounds the same.'],
  ['urdu', 'Urdu script (اردو)', 'The avatar reads an Urdu-script copy. Some voices read it with a Persian or Arabic accent, so compare first.'],
  ['roman', 'Roman as written', 'The avatar reads your Roman Urdu directly (only spelling tidied and your list below applied). Cheapest, but many words come out wrong.'],
]

// Settings card: which script the avatar reads, your pronunciation list, and a try-it box.
export default function PronounceCard({ p, u }) {
  const list = p.pronunciations || []
  const setList = l => u('pronunciations', l)
  const [sample, setSample] = useState('Agar aap Amazon pe business start karna chahte hain, toh pehle yeh ek ghalti mat karna.')
  const [res, setRes] = useState({})
  const [busy, setBusy] = useState('')
  const tryIt = async (mode, listen) => {
    if (listen && !confirm('This asks HeyGen for a short audio clip in your voice. It costs a few cents from your HeyGen API balance. Continue?')) return
    setBusy(mode + listen)
    try { const r = await act(() => api('/voice/try', { method: 'POST', body: { text: sample, mode, listen } })); if (r) setRes(x => ({ ...x, [mode]: r })) } catch { } finally { setBusy('') }
  }
  return <div className="card" style={{ gridColumn: 'span 2' }}>
    <h2>Avatar pronunciation (Roman Urdu videos)</h2>
    <p className="small muted" style={{ marginBottom: 10 }}>Your script and subtitles stay in Roman Urdu. Only the copy the AI avatar reads aloud changes, so it speaks like a Pakistani instead of reading the English letters. Remember to press Save settings.</p>
    <div className="field"><label>What the avatar reads</label>
      <select value={p.avatar_voice_script || 'hindi'} onChange={e => u('avatar_voice_script', e.target.value)}>{VOICE_MODES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
      <div className="small dim" style={{ marginTop: 4 }}>{(VOICE_MODES.find(m => m[0] === (p.avatar_voice_script || 'hindi')) || [])[2]}</div></div>
    <label>My pronunciation list (word in the script → how it must sound)</label>
    <table><tbody>
      {list.map((x, i) => <tr key={i}>
        <td><input value={x.write} placeholder="FBA" onChange={e => setList(list.map((y, j) => j === i ? { ...y, write: e.target.value } : y))} /></td>
        <td><input value={x.say} placeholder="ef bee ay" onChange={e => setList(list.map((y, j) => j === i ? { ...y, say: e.target.value } : y))} /></td>
        <td><button className="btn sm danger" onClick={() => setList(list.filter((_, j) => j !== i))}>Remove</button></td></tr>)}
    </tbody></table>
    <button className="btn sm" style={{ marginTop: 6 }} onClick={() => setList([...list, { write: '', say: '' }])}>+ Add a word</button>
    <div className="small dim" style={{ marginTop: 4 }}>Examples: FBA → ef bee ay · 1688 → sola aath aath · Yiwu → ee-woo · Saudi → saoodi. Write the sound in Roman, Hindi or Urdu letters.</div>
    <div className="field" style={{ marginTop: 14 }}><label>Try a sentence</label><textarea rows={2} value={sample} onChange={e => setSample(e.target.value)} /></div>
    <div className="small dim" style={{ marginBottom: 8 }}>"Show" uses Claude (a fraction of a cent; free for Roman). "Listen" also uses HeyGen (a few cents) and asks first. Save settings before trying so your list is used.</div>
    <div className="grid g3">{VOICE_MODES.map(([k, l]) => <div key={k} className="card" style={{ margin: 0 }}>
      <b className="small">{l}</b>
      <div className="row" style={{ margin: '6px 0' }}><button className="btn sm" disabled={!!busy} onClick={() => tryIt(k, false)}>{busy === k + false ? '…' : 'Show'}</button>
        <button className="btn sm" disabled={!!busy} onClick={() => tryIt(k, true)}>{busy === k + true ? '…' : 'Listen'}</button></div>
      {res[k] && <div className="small" style={{ whiteSpace: 'pre-wrap', direction: k === 'urdu' ? 'rtl' : 'ltr' }}>{res[k].text}</div>}
      {res[k]?.audio_url && <audio controls src={res[k].audio_url} style={{ width: '100%', marginTop: 6 }} />}
    </div>)}</div>
  </div>
}

// Project page panel: the exact text the avatar will read, editable before HeyGen makes the take.
export function VoiceTextPanel({ P, reload }) {
  const vt = P.data?.voice_text
  const [edit, setEdit] = useState(null)
  const [audio, setAudio] = useState(null)
  const [busy, setBusy] = useState(false)
  const done = !!P.data?.heygen_video_id
  const make = async () => { try { await act(() => api(`/projects/${P.id}/voice-text`, { method: 'POST', body: { action: 'make' } }), 'Voice text ready'); reload() } catch { } }
  const save = async () => { try { await act(() => api(`/projects/${P.id}/voice-text`, { method: 'POST', body: { action: 'save', text: edit } }), 'Saved: the avatar will read your version'); setEdit(null); reload() } catch { } }
  const retake = async () => {
    if (!confirm('Make a new avatar take with the current script and pronunciation? HeyGen charges for it again (about $0.90 for 45 seconds with Avatar III). The video is then edited again automatically.')) return
    try { await act(() => api(`/projects/${P.id}/new-avatar-take`, { method: 'POST' }), 'Making a new avatar take'); reload() } catch { }
  }
  const listen = async () => {
    if (!confirm('Hear the whole text in your voice before making the video? HeyGen charges a few cents for this audio clip.')) return
    setBusy(true); try { const r = await act(() => api(`/projects/${P.id}/voice-text`, { method: 'POST', body: { action: 'listen' } })); setAudio(r.audio_url) } catch { } finally { setBusy(false) }
  }
  const reset = async () => { try { await act(() => api(`/projects/${P.id}/voice-text`, { method: 'POST', body: { action: 'reset' } }), 'Back to automatic'); reload() } catch { } }
  return <div className="card">
    <div className="row between"><h2>What the avatar will say</h2>
      <div className="row">
        {edit === null && <button className="btn sm" onClick={make}>{vt ? 'Make again' : 'Make it now'}</button>}
        {edit === null && vt && <button className="btn sm" disabled={busy} onClick={listen}>{busy ? '…' : 'Listen'}</button>}
        {edit === null && vt && <button className="btn sm" onClick={() => setEdit(vt.text)}>Edit</button>}
        {edit !== null && <><button className="btn sm green" onClick={save}>Save my version</button><button className="btn sm" onClick={() => setEdit(null)}>Cancel</button></>}
        {vt?.edited && edit === null && <button className="btn sm" onClick={reset}>Use automatic</button>}
        {done && edit === null && <button className="btn sm primary" onClick={retake}>Make a new avatar take</button>}</div></div>
    <p className="small muted" style={{ marginBottom: 8 }}>Subtitles stay in Roman Urdu. This is the copy sent to HeyGen so your avatar pronounces every word like you do{vt ? ` (${{ hindi: 'Hindi letters', urdu: 'Urdu script', roman: 'Roman' }[vt.mode] || vt.mode}${vt.edited ? ', edited by you' : ''})` : ''}. {done ? 'This video already has an avatar take, made with the text it had then. Press "Make it now" to see the corrected copy, Listen to check it, then press "Make a new avatar take".' : vt ? 'Check it and fix any word before the avatar step runs.' : 'It is made automatically at the avatar step, or press "Make it now" to check it first (uses Claude, a fraction of a cent).'}</p>
    {edit !== null ? <textarea rows={6} value={edit} onChange={e => setEdit(e.target.value)} style={{ direction: vt?.mode === 'urdu' ? 'rtl' : 'ltr' }} />
      : vt && (vt.pairs?.length ? <div className="row" style={{ flexWrap: 'wrap', gap: 6, direction: vt.mode === 'urdu' ? 'rtl' : 'ltr' }}>
        {vt.pairs.map(([r, v], i) => <span key={i} style={{ display: 'inline-flex', flexDirection: 'column', alignItems: 'center', padding: '2px 6px', border: '1px solid var(--line, #ddd)', borderRadius: 6 }}><span style={{ fontSize: 16 }}>{v}</span><span className="small dim">{r}</span></span>)}</div>
        : <div style={{ whiteSpace: 'pre-wrap', direction: vt.mode === 'urdu' ? 'rtl' : 'ltr', fontSize: 15 }}>{vt.text}</div>)}
    {audio && <audio controls autoPlay src={audio} style={{ width: '100%', marginTop: 8 }} />}
    {vt?.pairs?.length > 0 && <div className="small dim" style={{ marginTop: 6 }}>Each box shows the word the avatar reads, with your Roman word under it. If a word sounds wrong when you press Listen, add it to Settings → Avatar pronunciation → My pronunciation list (e.g. "de" → "dey"), save, then press Make again.</div>}
  </div>
}
