import React from 'react';
import { createRoot } from 'react-dom/client';
import { formatDiff } from './diff';
import './style.css';

type TestResult = { passed: boolean; failed: string[]; output: string };
type RunReport = {
  patch?: string;
  trace?: { trace?: { status?: string; attempts?: number; explanation?: string; test_result?: TestResult } };
  error?: string;
};
type Run = { run_id: string; status: string; issue_text?: string; report?: RunReport };
type RepoStatus = 'idle' | 'indexing' | 'ready' | 'failed';

const apiBase = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '');
const apiNotConfigured = apiBase === '/api' && !['localhost', '127.0.0.1'].includes(window.location.hostname);
function apiUrl(path: string): string {
  const endpoint = path.replace(/^\/api/, '');
  return apiBase === '/api' ? path : `${apiBase}${endpoint}`;
}

async function api<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(apiUrl(url), options);
  const body = await response.text();
  let data: {detail?: unknown};
  try {
    data = JSON.parse(body) as {detail?: unknown};
  } catch {
    if (apiNotConfigured) {
      throw new Error('The agent API is not connected yet. Deploy the Python API and set VITE_API_BASE_URL in Vercel.');
    }
    throw new Error(`The API returned an unexpected response (HTTP ${response.status}). Check the API URL and logs.`);
  }
  if (!response.ok) {
    const detail = typeof data.detail === 'string' ? data.detail : 'Request failed';
    throw new Error(detail);
  }
  return data as T;
}

function App() {
  const [repoUrl, setRepoUrl] = React.useState('https://github.com/veerchavan62/bug-finder');
  const [repoId, setRepoId] = React.useState('');
  const [repoStatus, setRepoStatus] = React.useState<RepoStatus>('idle');
  const [issue, setIssue] = React.useState('');
  const [testIds, setTestIds] = React.useState('');
  const [run, setRun] = React.useState<Run | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [message, setMessage] = React.useState('');

  React.useEffect(() => {
    if (!repoId || repoStatus !== 'indexing') return;
    const poll = window.setInterval(async () => {
      try {
        const state = await api<{status: RepoStatus}>(`/api/repos/${repoId}/status`);
        setRepoStatus(state.status);
        if (state.status === 'ready') setMessage('Repository indexed and ready.');
        if (state.status === 'failed') setMessage('Indexing failed. Check the API logs and try again.');
      } catch (error) {
        setMessage(error instanceof Error ? error.message : 'Could not check repository status.');
        setRepoStatus('failed');
      }
    }, 1800);
    return () => window.clearInterval(poll);
  }, [repoId, repoStatus]);

  React.useEffect(() => {
    if (!run?.run_id || !['queued', 'running'].includes(run.status)) return;
    const events = new EventSource(apiUrl(`/api/runs/${run.run_id}/events`));
    events.onmessage = async event => {
      const state = JSON.parse(event.data) as {status: string};
      setRun(current => current ? {...current, status: state.status} : current);
      if (state.status === 'completed' || state.status === 'failed') {
        events.close();
        try {
          const result = await api<Run>(`/api/runs/${run.run_id}`);
          setRun(result);
        } catch (error) {
          setMessage(error instanceof Error ? error.message : 'Could not load the run report.');
        }
      }
    };
    events.onerror = () => {
      events.close();
      setMessage('Live updates disconnected. The run may still be available in its report.');
    };
    return () => events.close();
  }, [run?.run_id]);

  async function connectRepository(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setMessage('');
    setRun(null);
    setRepoId('');
    setRepoStatus('indexing');
    try {
      const result = await api<{id: string; status: RepoStatus}>('/api/repos', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({url: repoUrl.trim()}),
      });
      setRepoId(result.id);
      setRepoStatus(result.status);
      setMessage(result.status === 'ready' ? 'Repository is ready.' : 'Indexing repository…');
    } catch (error) {
      setRepoStatus('failed');
      setMessage(error instanceof Error ? error.message : 'Could not connect repository.');
    } finally {
      setBusy(false);
    }
  }

  async function startRun(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setMessage('');
    try {
      const failTests = testIds.split(/[\n,]/).map(value => value.trim()).filter(Boolean);
      const result = await api<{run_id: string; status: string}>(`/api/repos/${repoId}/ask`, {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({issue_text: issue.trim(), fail_tests: failTests}),
      });
      setRun({run_id: result.run_id, status: result.status, issue_text: issue.trim()});
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Could not start the run.');
    } finally {
      setBusy(false);
    }
  }

  async function copyPatch() {
    try {
      await navigator.clipboard.writeText(patch);
      setMessage('Patch copied to clipboard.');
    } catch {
      setMessage('Clipboard access is unavailable. Select the diff to copy it.');
    }
  }

  const patch = run?.report?.patch ?? '';
  const finalState = run?.report?.trace?.trace;
  const testResult = finalState?.test_result;
  const running = run && ['queued', 'running'].includes(run.status);

  return <div className="app-shell">
    <header className="topbar"><a className="brand" href="#top"><span className="brand-mark">R</span>repo-agent</a><span className="topbar-note">Python bug-fixing workspace</span></header>
    <main id="top" className="layout">
      <section className="intro"><div className="eyebrow">ISSUE → PATCH → TESTS</div><h1>Try a bug fix.</h1><p>Connect a GitHub repository, describe a bug, and review the agent's patch and test results.</p></section>

      {apiNotConfigured && <p className="notice notice-error" role="status">The web page is live, but the agent API is not connected yet. Deploy the Python API and set <code>VITE_API_BASE_URL</code> in Vercel to enable repository indexing and runs.</p>}

      <section className="card"><div className="card-heading"><span className="step-number">1</span><div><h2>Connect a repository</h2><p>Index a public GitHub repository to get started.</p></div></div>
        <form onSubmit={connectRepository} className="form-row">
          <label className="field grow"><span>GitHub repository URL</span><input type="url" required value={repoUrl} onChange={e => setRepoUrl(e.target.value)} placeholder="https://github.com/owner/repo" /></label>
          <button className="button secondary" type="submit" disabled={busy || repoStatus === 'indexing' || apiNotConfigured}>{repoStatus === 'indexing' ? <><i className="spinner"/> Indexing</> : 'Connect'}</button>
        </form>
        {repoId && <div className={`inline-status ${repoStatus}`}><span className="status-dot"/>{repoStatus === 'ready' ? 'Repository ready' : repoStatus === 'failed' ? 'Indexing failed' : 'Indexing repository'}</div>}
      </section>

      <section className={`card ${repoStatus !== 'ready' ? 'card-muted' : ''}`}><div className="card-heading"><span className="step-number">2</span><div><h2>Describe the issue</h2><p>Include the behavior you expected and what happened instead.</p></div></div>
        <form onSubmit={startRun}>
          <label className="field"><span>Issue description</span><textarea required minLength={1} value={issue} onChange={e => setIssue(e.target.value)} placeholder="Example: Passing an empty string to parse_value raises IndexError. It should return an empty result." disabled={repoStatus !== 'ready'} /></label>
          <label className="field"><span>Failing pytest ID</span><textarea className="test-input" required value={testIds} onChange={e => setTestIds(e.target.value)} placeholder={'tests/test_parser.py::test_empty_value\nOne test per line'} disabled={repoStatus !== 'ready'} /></label>
          <div className="submit-row"><span className="hint">Tests run in an isolated Docker container.</span><button className="button primary" type="submit" disabled={busy || repoStatus !== 'ready' || !issue.trim() || !testIds.trim() || Boolean(running)}>{busy ? 'Starting…' : 'Run agent'}<span aria-hidden="true">→</span></button></div>
        </form>
      </section>

      {message && <p className={`notice ${repoStatus === 'failed' ? 'notice-error' : ''}`} role="status">{message}</p>}

      {run && <section className="card results" aria-live="polite"><div className="results-heading"><div><div className="eyebrow">AGENT RUN</div><h2>{running ? 'Working on the issue' : run.status === 'completed' ? 'Run complete' : 'Run finished'}</h2></div><span className={`badge ${running ? 'badge-running' : run.status === 'completed' ? 'badge-success' : 'badge-error'}`}>{run.status}</span></div>
        {running ? <div className="progress-panel"><i className="spinner large"/><div><strong>Analyzing code and testing a patch</strong><p>The agent is locating relevant files, trying a fix, and running the selected tests.</p></div></div> : <>
          {run.report?.error && <div className="notice notice-error">{run.report.error}</div>}
          {finalState?.explanation && <p className="result-summary">{finalState.explanation} {finalState.attempts ? `Attempts: ${finalState.attempts}.` : ''}</p>}
          {testResult && <div className={`test-result ${testResult.passed ? 'test-pass' : 'test-fail'}`}><div className="test-title"><strong>{testResult.passed ? '✓ Tests passed' : 'Tests failed'}</strong>{testResult.failed.length > 0 && <span>{testResult.failed.join(', ')}</span>}</div>{testResult.output && <details><summary>Test output</summary><pre>{testResult.output}</pre></details>}</div>}
          {patch && <div className="patch-section"><div className="patch-title"><h3>Proposed patch</h3><button className="copy-button" onClick={copyPatch}>Copy diff</button></div><pre className="diff">{formatDiff(patch).map((line, index) => <span className={`diff-${line.kind}`} key={index}>{line.text}{'\n'}</span>)}</pre></div>}
          {!patch && !run.report?.error && <p className="hint">No patch was returned for this run.</p>}
        </>}
      </section>}
      <footer>Review every patch before applying it to your repository.</footer>
    </main>
  </div>;
}

createRoot(document.getElementById('root')!).render(<React.StrictMode><App /></React.StrictMode>);

