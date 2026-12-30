import { useCallback, useEffect, useState } from 'react';
import { API_BASE, apiFetch, request } from '../api/client';
import './LandscapePanel.css';

type Job = {
  id: string; seed: number; engine: string; spent: number; budget: number;
  state: 'queued' | 'running' | 'failed' | 'cancelled' | 'done'; error: string | null;
};
type Queue = { jobs: Job[]; engines: string[]; steps: number };
const path = '/landscapes';

export function LandscapePanel() {
  const [queue, setQueue] = useState<Queue>();
  const [error, setError] = useState('');
  const [offline, setOffline] = useState('');
  const [busy, setBusy] = useState(false);
  const refresh = useCallback(async () => {
    try {
      setQueue(await request<Queue>(path, {}, 'Cola no disponible'));
      setOffline('');
    } catch (reason) { setOffline(String(reason)); }
  }, []);
  useEffect(() => {
    let stopped = false;
    let timer: number;
    async function poll() {
      await refresh();
      if (!stopped) timer = window.setTimeout(poll, 600);
    }
    void poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, [refresh]);
  async function send(url: string, body: object) {
    setBusy(true);
    try {
      await request(url, { method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify(body) }, 'Error de trabajo');
      setError('');
      await refresh();
    } catch (reason) { setError(String(reason)); }
    finally { setBusy(false); }
  }
  async function download(id: string) {
    try {
      const response = await apiFetch(API_BASE + path + '/' + id + '/image');
      if (!response.ok) throw Error('Descarga no disponible');
      const link = document.createElement('a');
      link.download = id + '.png';
      link.href = URL.createObjectURL(await response.blob());
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 10000);
    } catch (reason) { setError(String(reason)); }
  }
  return <section className="panel workspace-panel landscapes">
    <h2>Paisajes en CPU</h2>
    <p>Genera un paisaje sin descargar modelos. Cada franja guardada cuesta un crédito. Reanudar conserva las franjas terminadas.</p>
    <form onSubmit={event => {
      event.preventDefault();
      const data = new FormData(event.currentTarget);
      void send(path, {engine:data.get('engine'),seed:Number(data.get('seed')),budget:Number(data.get('budget'))});
    }}>
      <label>Paleta<select name="engine">{queue?.engines.map(e=><option key={e}>{e}</option>)}</select></label>
      <label>Semilla<input required type="number" name="seed" min={0} max={2147483647} defaultValue={42}/></label>
      <label>Límite de créditos<input required type="number" name="budget" min={20} max={1000} defaultValue={20}/></label>
      <button type="submit" disabled={!queue || busy || !!offline}>Crear paisaje</button>
    </form>
    {(error || offline) && <p role="alert">{offline || error}</p>}
    {queue?.jobs.length === 0 && <p>Tu primera vista previa aparecerá aquí.</p>}
    {queue?.jobs.map(job => {
      const resume = job.state === 'cancelled' || job.state === 'failed';
      const route = path + '/' + job.id;
      return <article key={job.id}>
        {job.spent > 0 && <img src={API_BASE + route + '/image?preview=true&step=' + job.spent} alt="Vista previa"/>}
        <div><strong>{job.engine} · {job.seed} · {job.id.slice(0,6)}</strong>
          <progress value={job.spent} max={queue.steps} aria-label="Franjas guardadas"/>
          <span>{job.state} · {job.spent} / {job.budget} créditos {job.error}</span></div>
        {job.state === 'done' ? <button onClick={()=>void download(job.id)}>Descargar PNG</button> :
          <button disabled={busy} onClick={()=>void send(route + (resume?'/resume':'/cancel'),{})}>
            {resume?'Reanudar':'Cancelar'}</button>}
      </article>;
    })}
  </section>;
}
