import React from 'react';
import { createRoot } from 'react-dom/client';
import { formatDiff } from './diff';
import './style.css';

const STAGES = ['cloning', 'detecting environment', 'installing dependencies', 'indexing and building graph',
  'running tests', 'triaging failures', 'localizing', 'patching', 'verifying', 'reporting'];
type Stage = {name: string; status: string};
type TestSummary = {passed?: boolean; failed?: string[]; output?: string; scope?: string} | null;
type Finding = {finding_id: string; title: string; root_cause: string; files_touched: string[]; diff: string;
  before_tests: TestSummary; after_tests: TestSummary; status: 'fixed' | 'partially fixed' | 'could not fix'; confidence: number};
type Analysis = {analysis_id: string; status: string; stage: string; stages: Stage[]; findings: Finding[];
  commit?: string | null; message?: string | null};

const apiBase = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '');
function apiUrl(path: string): string {
  const endpoint = path.replace(/^\/api/, '');
  return apiBase === '/api' ? path : `${apiBase}${endpoint}`;
}

async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(apiUrl(path), options);
  const body = await response.text();
  let data: {detail?: unknown};
  try { data = JSON.parse(body) as {detail?: unknown}; }
  catch { throw new Error(`The analysis service returned an unexpected response (HTTP ${response.status}).`); }
  if (!response.ok) {
    const detail = typeof data.detail === 'string' ? data.detail : response.status === 422
      ? 'Enter a valid GitHub repository URL and optional branch or ref.' : 'Could not start the analysis.';
    throw new Error(detail);
  }
  return data as T;
}

function App() {
  const [repoUrl, setRepoUrl] = React.useState('');
  const [ref, setRef] = React.useState('');
  const [issueNumber, setIssueNumber] = React.useState('');
  const [focusText, setFocusText] = React.useState('');
  const [analysis, setAnalysis] = React.useState<Analysis | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState('');
  const [connectionMessage, setConnectionMessage] = React.useState('');

  React.useEffect(() => {
    if (!analysis?.analysis_id || !['queued', 'running'].includes(analysis.status)) return;
    let active = true;
    let pollTimer = 0;
    const refresh = async () => {
      try {
        const result = await api<Analysis>(`/api/analyses/${analysis.analysis_id}`);
        if (active) {
          setAnalysis(result);
          setConnectionMessage('');
        }
        if (active && ['queued', 'running'].includes(result.status)) {
          pollTimer = window.setTimeout(refresh, 2500);
        }
      } catch {
        if (active) {
          setConnectionMessage('Connection interrupted. Retrying progress updates…');
          pollTimer = window.setTimeout(refresh, 5000);
        }
      }
    };
    const events = new EventSource(apiUrl(`/api/analyses/${analysis.analysis_id}/events`));
    events.onmessage = event => {
      try {
        const result = JSON.parse(event.data) as Analysis;
        if (active) {
          setAnalysis(result);
          setConnectionMessage('');
        }
        if (!['queued', 'running'].includes(result.status)) events.close();
      } catch { /* polling below remains the fallback */ }
    };
    events.onerror = () => { events.close(); void refresh(); };
    return () => { active = false; events.close(); window.clearTimeout(pollTimer); };
  }, [analysis?.analysis_id, analysis?.status]);

  async function analyze(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError('');
    setConnectionMessage('');
    setAnalysis(null);
    try {
      const body: Record<string, string | number> = {repo_url: repoUrl.trim()};
      if (ref.trim()) body.ref = ref.trim();
      if (issueNumber.trim()) body.issue_number = Number(issueNumber);
      if (focusText.trim()) body.focus_text = focusText.trim();
      const result = await api<{analysis_id: string}>('/api/analyses', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
      });
      setAnalysis({analysis_id: result.analysis_id, status: 'queued', stage: 'cloning', stages: [], findings: []});
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not start the analysis.');
    } finally { setBusy(false); }
  }

  function downloadPatch() {
    const patch = (analysis?.findings ?? []).filter(item => item.diff).map(item => item.diff).join('\n');
    if (!patch) return;
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([patch], {type: 'text/x-diff'}));
    link.download = 'repo-agent-findings.patch';
    link.click();
    URL.revokeObjectURL(link.href);
  }

  const running = Boolean(analysis && ['queued', 'running'].includes(analysis.status));
  const completed = Boolean(analysis && !running);
  const stages = new Map((analysis?.stages ?? []).map(stage => [stage.name, stage.status]));
  const patchCount = (analysis?.findings ?? []).filter(item => item.diff).length;

  return <div className="app-shell">
    <header className="topbar"><a className="brand" href="#top"><span className="brand-mark">R</span>repo-agent</a><span className="topbar-note">Autonomous repository analysis</span></header>
    <main id="top" className="layout">
      <section className="intro"><h1>Trace a repository failure.</h1>
        <p>Give repo-agent a GitHub repository to run its tests, investigate failures, and return a patch you can review.</p>
        <p className="intro-note">Read-only: nothing is pushed to GitHub.</p></section>

      <section className="card">
        <form onSubmit={analyze}>
          <label className="field"><span>GitHub repository URL</span><input aria-label="GitHub repository URL" type="url" required
            value={repoUrl} onChange={event => setRepoUrl(event.target.value)}
            placeholder="https://github.com/owner/repository" /></label>
          <label className="field"><span>Branch or ref <em>(optional)</em></span><input aria-label="Branch or ref (optional)" type="text" value={ref}
            onChange={event => setRef(event.target.value)} placeholder="main" /></label>
          <details className="advanced"><summary>Advanced (optional)</summary>
            <label className="field"><span>Issue number to focus on <em>(optional)</em></span><input type="number" min="1" value={issueNumber}
              onChange={event => setIssueNumber(event.target.value)} placeholder="e.g. 42" /></label>
            <label className="field"><span>Additional description <em>(optional)</em></span><textarea value={focusText}
              onChange={event => setFocusText(event.target.value)} placeholder="Anything specific the analysis should focus on?" /></label>
          </details>
          <div className="submit-row">
            <button className="button primary" type="submit" disabled={busy || running}>{busy ? 'Starting…' : 'Analyze repository'}<span aria-hidden="true">→</span></button>
          </div>
        </form>
      </section>

      {error && <p className="notice notice-error" role="alert">{error}</p>}

      {analysis && <section className="card results">
        <div className="results-heading"><div>
          <h2 aria-live="polite">{running ? 'Analyzing your repository' : analysis.status === 'unsupported' ? 'Project not supported' : analysis.status === 'failed' ? 'Analysis couldn’t finish' : analysis.status === 'completed' ? 'Analysis complete' : 'Analysis status'}</h2></div>
          <span role="status" className={`badge ${running ? 'badge-running' : analysis.status === 'completed' ? 'badge-success' : 'badge-error'}`}>{statusLabel(analysis.status)}</span></div>
        {connectionMessage && <p className="notice" role="status">{connectionMessage}</p>}
        {running && <div className="stage-list" aria-label="Analysis progress">{STAGES.map((stage, index) => {
          const state = stages.get(stage) ?? (stage === analysis.stage ? 'running' : 'pending');
          return <div className={`stage-row stage-${state}`} key={stage}><span className="stage-icon">{state === 'complete' ? '✓' : state === 'running' ? <i className="spinner"/> : index + 1}</span><span>{stage}</span>{state === 'running' && <small>In progress</small>}</div>;
        })}</div>}
        {analysis.message && <p className={analysis.status === 'failed' || analysis.status === 'unsupported' ? 'analysis-message' : 'result-summary'}>{analysis.message}</p>}
        {analysis.commit && <p className="hint">Analyzed commit <code>{analysis.commit.slice(0, 12)}</code></p>}
        {completed && analysis.findings.length > 0 && <><div className="findings-heading"><h3>Findings <span>{analysis.findings.length}</span></h3>
          {patchCount > 0 && <button className="button secondary" onClick={downloadPatch}>Download patch</button>}</div>
          <div className="finding-list">{analysis.findings.map(finding => <details className="finding" key={finding.finding_id}>
            <summary><span className="finding-title">{finding.title}</span><span className={`finding-status status-${finding.status.replaceAll(' ', '-')}`}>{finding.status}</span></summary>
            <div className="finding-content"><h4>Root cause</h4><p className="root-cause">{finding.root_cause}</p>
              <p><strong>Confidence:</strong> {Math.round(finding.confidence * 100)}%</p>
              <h4>Files touched</h4>{finding.files_touched?.length ? <ul>{finding.files_touched.map(file => <li key={file}><code>{file.replace(/^[ab]\//, '')}</code></li>)}</ul> : <p className="hint">No files changed.</p>}
              <h4>Before</h4><TestSummaryView result={finding.before_tests}/><h4>After</h4><TestSummaryView result={finding.after_tests}/>
              {finding.diff && <><h4>Proposed diff</h4><pre className="diff">{formatDiff(finding.diff).map((line, index) => <span className={`diff-${line.kind}`} key={index}>{line.text}{'\n'}</span>)}</pre></>}
            </div>
          </details>)}</div>
        </>}
        {completed && analysis.findings.length === 0 && <div className="empty-findings"><strong>No failing tests or detectable bugs found.</strong><p>Nothing was changed or pushed to GitHub.</p></div>}
      </section>}
      <footer>Review every proposed patch before applying it to your repository.</footer>
    </main>
  </div>;
}

function statusLabel(status: string) {
  const labels: Record<string, string> = {
    queued: 'Queued',
    running: 'Running',
    completed: 'Completed',
    failed: 'Failed',
    unsupported: 'Unsupported',
  };
  return labels[status] ?? status.replaceAll('_', ' ');
}

function TestSummaryView({result}: {result: TestSummary}) {
  if (!result) return <p className="hint">No automated test result available.</p>;
  return <div className={`test-result ${result.passed ? 'test-pass' : 'test-fail'}`}>
    <div className="test-title"><strong>{result.passed ? '✓ Passed' : 'Failed'}</strong>
      {result.failed?.length ? <span>{result.failed.join(', ')}</span> : null}</div>
    {result.scope && <p className="hint">Checked: {result.scope}</p>}
    {result.output && <details><summary>Test output</summary><pre>{result.output}</pre></details>}
  </div>;
}

export {App};
if (typeof document !== 'undefined') {
  createRoot(document.getElementById('root')!).render(<React.StrictMode><App /></React.StrictMode>);
}

