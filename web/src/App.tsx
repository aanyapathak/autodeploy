import { FormEvent, useCallback, useEffect, useState } from 'react';
import { ApiRequestError, apiFetch, setCsrfToken } from './api';
import { CopyDigest, StatusBadge, friendlyEnvName, shortDigest } from './components/StatusHelpers';
import type {
  Artifact,
  AuthMeResponse,
  DeployPreviewResponse,
  OverviewEnvRow,
  ReleaseEvent,
  ReleaseRecord,
  User,
} from './types';

type Tab = 'overview' | 'deploy' | 'releases' | 'environments' | 'artifacts' | 'operations' | 'settings';

function parseRoute(pathname: string): { tab: Tab; detailId: string | null } {
  const clean = pathname.replace(/\/+$/, '') || '/';
  if (clean === '/' || clean === '/overview') return { tab: 'overview', detailId: null };
  if (clean === '/deploy' || clean === '/updates') return { tab: 'deploy', detailId: null };
  if (clean === '/releases' || clean === '/history') return { tab: 'releases', detailId: null };
  if (clean.startsWith('/releases/')) return { tab: 'releases', detailId: clean.slice('/releases/'.length) };
  if (clean === '/environments') return { tab: 'environments', detailId: null };
  if (clean === '/artifacts') return { tab: 'artifacts', detailId: null };
  if (clean.startsWith('/artifacts/')) return { tab: 'artifacts', detailId: clean.slice('/artifacts/'.length) };
  if (clean === '/operations') return { tab: 'operations', detailId: null };
  if (clean === '/settings') return { tab: 'settings', detailId: null };
  return { tab: 'overview', detailId: null };
}

export function App() {
  const initial = parseRoute(window.location.pathname);
  const [tab, setTab] = useState<Tab>(initial.tab);
  const [detailId, setDetailId] = useState<string | null>(initial.detailId);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const [auth, setAuth] = useState<AuthMeResponse | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [authError, setAuthError] = useState<string | null>(null);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');

  const [overviewEnvs, setOverviewEnvs] = useState<OverviewEnvRow[]>([]);
  const [recentReleases, setRecentReleases] = useState<ReleaseRecord[]>([]);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [activeEnv, setActiveEnv] = useState<string>('test-site');
  const [globalError, setGlobalError] = useState<string | null>(null);

  // Deploy / Updates wizard state
  const [deployEnv, setDeployEnv] = useState<string>('test-site');
  const [deployArtifact, setDeployArtifact] = useState<string>('app-v2-good');
  const [deployStep, setDeployStep] = useState<'select' | 'preview'>('select');
  const [preview, setPreview] = useState<DeployPreviewResponse | null>(null);
  const [deployIdemKey, setDeployIdemKey] = useState<string>(() => `ui-${Date.now()}`);
  const [deployBusy, setDeployBusy] = useState(false);
  const [staleConflict, setStaleConflict] = useState<string | null>(null);

  // Releases list & detail
  const [releaseList, setReleaseList] = useState<ReleaseRecord[]>([]);
  const [releaseTotal, setReleaseTotal] = useState(0);
  const [releaseOffset, setReleaseOffset] = useState(0);
  const [selectedRelease, setSelectedRelease] = useState<{
    release: ReleaseRecord;
    events: ReleaseEvent[];
    environment: OverviewEnvRow | null;
    routed_state: { routed: boolean; routed_digest: string | null; routed_slot: string | null };
  } | null>(null);
  const [rollbackPreview, setRollbackPreview] = useState<{
    target: Artifact | null;
    target_release_id: string | null;
    current_release_id?: string | null;
    already_at_target?: boolean;
    schema_compatible: boolean;
    compatibility_reason: string;
    expected_generation: number;
    checked_at?: string;
  } | null>(null);
  const [rollbackReason, setRollbackReason] = useState('Operator rollback review');
  const [selectedArtifact, setSelectedArtifact] = useState<Artifact | null>(null);

  // Operations & Settings
  const [opsSummary, setOpsSummary] = useState<Record<string, unknown> | null>(null);
  const [usersList, setUsersList] = useState<Array<User & { active: boolean; created_at: string }>>([]);
  const [backupJson, setBackupJson] = useState<string | null>(null);
  const [newUser, setNewUser] = useState({ username: '', password: '', role: 'operator' });
  const [newArt, setNewArt] = useState({
    artifact_id: '',
    display_name: '',
    image_digest: '',
    configuration_version: 'cfg-2026.12.18',
    schema_version: '2',
    commit_sha: '',
  });
  const [notice, setNotice] = useState<string | null>(null);

  const navigate = useCallback((nextTab: Tab, nextId: string | null = null) => {
    setTab(nextTab);
    setDetailId(nextId);
    setMobileMenuOpen(false);
    setNotice(null);
    let url = '/';
    if (nextTab === 'overview') url = '/overview';
    else if (nextTab === 'deploy') url = '/deploy';
    else if (nextTab === 'releases') url = nextId ? `/releases/${nextId}` : '/releases';
    else if (nextTab === 'environments') url = '/environments';
    else if (nextTab === 'artifacts') url = nextId ? `/artifacts/${nextId}` : '/artifacts';
    else if (nextTab === 'operations') url = '/operations';
    else if (nextTab === 'settings') url = '/settings';
    window.history.pushState({}, '', url);
  }, []);

  useEffect(() => {
    const onPop = () => {
      const parsed = parseRoute(window.location.pathname);
      setTab(parsed.tab);
      setDetailId(parsed.detailId);
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  const loadWorkspace = useCallback(async () => {
    try {
      setGlobalError(null);
      const [ov, artRes] = await Promise.all([
        apiFetch<{ environments: OverviewEnvRow[]; recent_releases: ReleaseRecord[] }>('/api/overview'),
        apiFetch<{ items: Artifact[] }>('/api/artifacts'),
      ]);
      setOverviewEnvs(ov.environments);
      setRecentReleases(ov.recent_releases);
      setArtifacts(artRes.items);
    } catch (err) {
      if (err instanceof ApiRequestError && err.status === 401) {
        setAuth({ authenticated: false, needs_bootstrap: false, user: null });
      } else {
        setGlobalError(err instanceof Error ? err.message : 'Failed to load workspace');
      }
    }
  }, []);

  const checkSession = useCallback(async () => {
    setAuthLoading(true);
    try {
      const me = await apiFetch<AuthMeResponse>('/api/auth/me');
      setAuth(me);
      setCsrfToken(me.csrf_token || null);
      if (me.authenticated) {
        await loadWorkspace();
      }
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Unable to reach LaunchControl API');
    } finally {
      setAuthLoading(false);
    }
  }, [loadWorkspace]);

  useEffect(() => {
    void checkSession();
  }, [checkSession]);

  const loadReleases = useCallback(async (offset = 0) => {
    const res = await apiFetch<{ items: ReleaseRecord[]; total: number }>(`/api/releases?limit=10&offset=${offset}`);
    setReleaseList(res.items);
    setReleaseTotal(res.total);
    setReleaseOffset(offset);
  }, []);

  const loadReleaseDetail = useCallback(async (relId: string) => {
    const detail = await apiFetch<{
      release: ReleaseRecord;
      events: ReleaseEvent[];
      environment: OverviewEnvRow | null;
      routed_state: { routed: boolean; routed_digest: string | null; routed_slot: string | null };
    }>(`/api/releases/${relId}`);
    setSelectedRelease(detail);
    try {
      const rb = await apiFetch<{
        target: Artifact | null;
        target_release_id: string | null;
        schema_compatible: boolean;
        compatibility_reason: string;
        expected_generation: number;
      }>('/api/rollback/preview', {
        method: 'POST',
        body: JSON.stringify({ environment: detail.release.environment }),
      });
      setRollbackPreview(rb);
    } catch {
      setRollbackPreview(null);
    }
  }, []);

  useEffect(() => {
    if (!auth?.authenticated) return;
    if (tab === 'releases') {
      if (detailId) void loadReleaseDetail(detailId);
      else void loadReleases(releaseOffset);
    } else if (tab === 'artifacts' && detailId) {
      void apiFetch<Artifact>(`/api/artifacts/${detailId}`).then(setSelectedArtifact);
    } else if (tab === 'operations') {
      void apiFetch<Record<string, unknown>>('/api/operations/summary').then(setOpsSummary);
    } else if (tab === 'settings' && auth.user?.role === 'admin') {
      void apiFetch<{ items: Array<User & { active: boolean; created_at: string }> }>('/api/users').then((r) =>
        setUsersList(r.items)
      );
    }
  }, [auth, tab, detailId, releaseOffset, loadReleaseDetail, loadReleases]);

  const handleAuthSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setAuthError(null);
    try {
      const endpoint = auth?.needs_bootstrap ? '/api/auth/bootstrap' : '/api/auth/login';
      const res = await apiFetch<{ user: User; csrf_token: string }>(endpoint, {
        method: 'POST',
        body: JSON.stringify({ username, password }),
      });
      setCsrfToken(res.csrf_token);
      setAuth({ authenticated: true, needs_bootstrap: false, user: res.user, csrf_token: res.csrf_token });
      setPassword('');
      await loadWorkspace();
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Sign-in failed');
    }
  };

  const handleLogout = async () => {
    try {
      await apiFetch('/api/auth/logout', { method: 'POST' });
    } finally {
      setCsrfToken(null);
      setAuth({ authenticated: false, needs_bootstrap: false, user: null });
    }
  };

  const handleReviewUpdate = async () => {
    setGlobalError(null);
    setStaleConflict(null);
    try {
      const [prev] = await Promise.all([
        apiFetch<DeployPreviewResponse>('/api/deploy/preview', {
          method: 'POST',
          body: JSON.stringify({ environment: deployEnv, artifact_id: deployArtifact }),
        }),
        loadWorkspace(),
      ]);
      setPreview(prev);
      setDeployIdemKey(`ui-${deployEnv}-${deployArtifact}-${Date.now()}`);
      setDeployStep('preview');
    } catch (err) {
      setGlobalError(err instanceof Error ? err.message : 'Could not prepare update preview');
    }
  };

  const handleConfirmDeploy = async () => {
    if (!preview) return;
    setDeployBusy(true);
    setGlobalError(null);
    setStaleConflict(null);
    try {
      const res = await apiFetch<{ release: ReleaseRecord }>('/api/deploy', {
        method: 'POST',
        body: JSON.stringify({
          environment: deployEnv,
          artifact_id: deployArtifact,
          expected_generation: preview.expected_generation,
          idempotency_key: deployIdemKey,
        }),
      });
      await loadWorkspace();
      await loadReleaseDetail(res.release.release_id);
      navigate('releases', res.release.release_id);
    } catch (err) {
      if (err instanceof ApiRequestError && err.status === 409 && err.code === 'stale_deployment_review') {
        const curRel = String(err.details.current_release_id || 'updated');
        const curDig = shortDigest(String(err.details.current_digest || ''));
        setStaleConflict(
          `${err.message} Current release is now ${curRel} (${curDig}). Refresh preview to review the updated target before applying.`
        );
      } else if (err instanceof ApiRequestError && err.status === 401) {
        setGlobalError('Your session expired. Sign in again to re-verify your changes before applying.');
        setAuth({ authenticated: false, needs_bootstrap: false, user: null });
      } else {
        setGlobalError(err instanceof Error ? err.message : 'Deployment failed');
      }
    } finally {
      setDeployBusy(false);
    }
  };

  const handleRollback = async (environment: string, expectedGeneration: number) => {
    setGlobalError(null);
    try {
      const res = await apiFetch<{ release: ReleaseRecord }>('/api/rollback', {
        method: 'POST',
        body: JSON.stringify({
          environment,
          expected_generation: expectedGeneration,
          reason: rollbackReason,
          idempotency_key: `rb-${environment}-${Date.now()}`,
        }),
      });
      await loadWorkspace();
      await loadReleaseDetail(res.release.release_id);
      navigate('releases', res.release.release_id);
    } catch (err) {
      if (err instanceof ApiRequestError && err.status === 409) {
        setGlobalError(`${err.message} Refresh release state before retrying rollback.`);
        if (detailId) void loadReleaseDetail(detailId);
      } else {
        setGlobalError(err instanceof Error ? err.message : 'Rollback failed');
      }
    }
  };

  const handleRegisterArtifact = async (e: FormEvent) => {
    e.preventDefault();
    setGlobalError(null);
    try {
      await apiFetch('/api/artifacts', {
        method: 'POST',
        body: JSON.stringify({
          artifact_id: newArt.artifact_id,
          display_name: newArt.display_name || newArt.artifact_id,
          image_digest: newArt.image_digest,
          digest_source: 'registry_manifest',
          configuration_version: newArt.configuration_version,
          schema_version: Number(newArt.schema_version),
          commit_sha: newArt.commit_sha.trim() || null,
          environment: 'test-site',
        }),
      });
      setNotice(`Registered immutable artifact ${newArt.artifact_id}.`);
      setNewArt({ ...newArt, artifact_id: '', display_name: '', image_digest: '', commit_sha: '' });
      await loadWorkspace();
    } catch (err) {
      setGlobalError(err instanceof Error ? err.message : 'Artifact registration failed');
    }
  };

  if (authLoading) {
    return (
      <main className="auth-container">
        <div className="card">Loading LaunchControl...</div>
      </main>
    );
  }

  if (!auth?.authenticated || !auth.user) {
    return (
      <main className="auth-container">
        <div className="card">
          <h1 className="page-title">LaunchControl</h1>
          <p className="page-subtitle">
            {auth?.needs_bootstrap
              ? 'First-time setup: create the initial administrator account.'
              : 'Sign in with an operator, viewer, or administrator account.'}
          </p>
          {authError && (
            <div className="alert alert-err" role="alert" style={{ marginTop: '1rem' }}>
              {authError}
            </div>
          )}
          <form onSubmit={handleAuthSubmit} style={{ marginTop: '1rem' }}>
            <div className="field">
              <label htmlFor="auth-user">Username</label>
              <input
                id="auth-user"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                autoComplete="username"
                placeholder="e.g. operator"
                required
              />
            </div>
            <div className="field">
              <label htmlFor="auth-pass">Password</label>
              <input
                id="auth-pass"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
                placeholder="Minimum 8 characters"
                required
              />
            </div>
            <button type="submit" className="btn btn-primary" style={{ width: '100%' }}>
              {auth?.needs_bootstrap ? 'Create admin account' : 'Sign in'}
            </button>
          </form>
        </div>
      </main>
    );
  }

  const user = auth.user;
  const canMutate = user.role === 'admin' || user.role === 'operator';
  const currentEnvRow = overviewEnvs.find((e) => e.environment === activeEnv) || overviewEnvs[0];

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-region">
        Skip to content
      </a>

      <header className="top-header">
        <div className="brand-group">
          <button
            type="button"
            className="mobile-menu-toggle"
            aria-expanded={mobileMenuOpen}
            aria-controls="primary-nav"
            onClick={() => setMobileMenuOpen((v) => !v)}
          >
            Menu
          </button>
          <span className="brand-title">LaunchControl</span>
          {currentEnvRow && (
            <span className="env-pill">
              Destination: <strong>{friendlyEnvName(currentEnvRow.environment, currentEnvRow.display_label)}</strong>
            </span>
          )}
        </div>

        <div className="account-group">
          <span className="badge badge-neutral">
            {user.username} ({user.role})
          </span>
          <button type="button" className="btn btn-sm" onClick={handleLogout}>
            Sign out
          </button>
        </div>
      </header>

      <div className="layout-body">
        <nav id="primary-nav" aria-label="Primary" className={`sidebar ${mobileMenuOpen ? 'open' : ''}`}>
          {(
            [
              ['overview', 'Overview'],
              ['deploy', 'Updates'],
              ['releases', 'History'],
              ['environments', 'Environments'],
              ['artifacts', 'Artifacts'],
              ['operations', 'Operations'],
              ['settings', 'Settings'],
            ] as Array<[Tab, string]>
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              className="nav-btn"
              aria-current={tab === id ? 'page' : undefined}
              onClick={() => navigate(id)}
            >
              {label}
            </button>
          ))}
        </nav>

        <main id="main-region" className="main-content">
          {globalError && (
            <div className="alert alert-err" role="alert">
              {globalError}
            </div>
          )}
          {notice && (
            <div className="alert alert-ok" role="status">
              {notice}
            </div>
          )}

          {tab === 'overview' && (
            <div>
              <div className="page-header">
                <div>
                  <h1 className="page-title">Overview — Which version is live?</h1>
                  <p className="page-subtitle">
                    Live version serving visitors, latest update attempt, and visitor save-and-read check per destination.
                  </p>
                </div>
                {canMutate ? (
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => {
                      setDeployEnv('test-site');
                      setDeployStep('select');
                      navigate('deploy');
                    }}
                  >
                    Try an app update safely
                  </button>
                ) : (
                  <span className="badge badge-neutral">Read-only viewer account</span>
                )}
              </div>

              {!canMutate && (
                <div className="alert alert-info">
                  You are signed in as a <strong>viewer</strong>. You can inspect live versions, release history, and
                  recovery reports, while update and rollback buttons are restricted to operators and administrators.
                </div>
              )}

              <section className="card" aria-labelledby="env-summary-heading">
                <h2 id="env-summary-heading" className="card-title">
                  Live environments
                </h2>
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>Environment</th>
                        <th>Version visitors see</th>
                        <th>Latest attempt</th>
                        <th>Business gate</th>
                        <th>Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {overviewEnvs.map((env) => (
                        <tr key={env.environment}>
                          <td>
                            <strong>{friendlyEnvName(env.environment, env.display_label)}</strong>
                            <div className="field-hint">
                              {env.disposable ? 'Disposable practice target' : env.target_type}
                            </div>
                          </td>
                          <td>
                            <div>{env.current_display_name || 'Not deployed yet'}</div>
                            <CopyDigest value={env.routed_state?.routed_digest || env.healthy_digest} />
                          </td>
                          <td>
                            {env.latest_attempt_release_id ? (
                              <div className="action-row">
                                <StatusBadge
                                  status={env.latest_attempt_status}
                                  verified={env.latest_attempt_recovery_verified}
                                />
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  onClick={() => navigate('releases', env.latest_attempt_release_id)}
                                >
                                  Inspect
                                </button>
                              </div>
                            ) : (
                              <span className="badge badge-neutral">No attempts</span>
                            )}
                          </td>
                          <td>
                            <StatusBadge status={env.business_gate_status} />
                          </td>
                          <td>
                            {canMutate && (!env.requires_admin || user.role === 'admin') ? (
                              <button
                                type="button"
                                className="btn btn-sm btn-primary"
                                onClick={() => {
                                  setActiveEnv(env.environment);
                                  setDeployEnv(env.environment);
                                  setDeployStep('select');
                                  navigate('deploy');
                                }}
                              >
                                Prepare update
                              </button>
                            ) : (
                              <span className="field-hint">
                                {env.requires_admin && user.role !== 'admin' ? 'Admin only' : 'View only'}
                              </span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>

              <section className="card" aria-labelledby="recent-rel-heading">
                <div className="page-header" style={{ marginBottom: '0.5rem' }}>
                  <h2 id="recent-rel-heading" className="card-title" style={{ margin: 0 }}>
                    Recent updates and recoveries
                  </h2>
                  <button type="button" className="btn btn-sm" onClick={() => navigate('releases')}>
                    View all history
                  </button>
                </div>
                {recentReleases.length === 0 ? (
                  <p className="field-hint">No updates recorded yet.</p>
                ) : (
                  <div className="table-scroll">
                    <table>
                      <thead>
                        <tr>
                          <th>Release</th>
                          <th>Environment</th>
                          <th>Status</th>
                          <th>Failing gate</th>
                          <th>Routed version</th>
                        </tr>
                      </thead>
                      <tbody>
                        {recentReleases.map((r) => (
                          <tr key={r.release_id}>
                            <td>
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => navigate('releases', r.release_id)}
                              >
                                {r.release_id}
                              </button>
                            </td>
                            <td>{friendlyEnvName(r.environment)}</td>
                            <td>
                              <StatusBadge status={r.status} verified={r.recovery_verified} />
                            </td>
                            <td>{r.failed_gate || '—'}</td>
                            <td className="mono">{shortDigest(r.routed_digest)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </div>
          )}

          {tab === 'deploy' && (
            <div>
              <div className="page-header">
                <div>
                  <h1 className="page-title">Try an app update safely</h1>
                  <p className="page-subtitle">
                    Compare what visitors currently see against your proposed build before applying any change.
                  </p>
                </div>
              </div>

              {!canMutate && (
                <div className="alert alert-warn" role="status">
                  Read-only mode: viewer accounts can preview differences, but applying an update requires an operator
                  or administrator account.
                </div>
              )}

              {staleConflict && (
                <div className="alert alert-err" role="alert">
                  <strong>Environment changed during review:</strong> {staleConflict}
                  <div style={{ marginTop: '0.5rem' }}>
                    <button type="button" className="btn btn-sm" onClick={handleReviewUpdate}>
                      Refresh preview
                    </button>
                  </div>
                </div>
              )}

              {deployStep === 'select' && (
                <div className="grid-2col-desktop">
                  <section className="card">
                    <h2 className="card-title">Step 1 — Choose destination and build</h2>
                    <div className="field">
                      <label htmlFor="deploy-env-select">Destination</label>
                      <select
                        id="deploy-env-select"
                        value={deployEnv}
                        onChange={(e) => {
                          setDeployEnv(e.target.value);
                          setActiveEnv(e.target.value);
                        }}
                      >
                        {overviewEnvs.map((e) => (
                          <option key={e.environment} value={e.environment}>
                            {friendlyEnvName(e.environment, e.display_label)}
                            {e.disposable ? ' — safe practice site' : ''}
                          </option>
                        ))}
                      </select>
                      <div className="field-hint">
                        Use <strong>Test site</strong> to practice updates and fault recovery safely outside production.
                      </div>
                    </div>

                    <div className="field">
                      <label htmlFor="deploy-art-select">Proposed version</label>
                      <select
                        id="deploy-art-select"
                        value={deployArtifact}
                        onChange={(e) => setDeployArtifact(e.target.value)}
                      >
                        {artifacts.map((a) => (
                          <option key={a.artifact_id} value={a.artifact_id}>
                            {a.display_name} ({a.artifact_id})
                          </option>
                        ))}
                      </select>
                      <div className="field-hint">
                        Every build is locked to an immutable SHA-256 digest rather than a mutable tag.
                      </div>
                    </div>

                    <button type="button" className="btn btn-primary" onClick={handleReviewUpdate}>
                      Review update
                    </button>
                  </section>

                  <aside className="card">
                    <h2 className="card-title">What happens next</h2>
                    <ol style={{ paddingLeft: '1.25rem', margin: 0 }}>
                      <li>Verify immutable digest and database schema compatibility.</li>
                      <li>Start the new slot alongside the live version without dropping visitors.</li>
                      <li>Verify health readiness and test that visitors can save and reopen an item.</li>
                      <li>Switch traffic only after checks pass — or automatically recover to the last working version.</li>
                    </ol>
                  </aside>
                </div>
              )}

              {deployStep === 'preview' && preview && (
                <div>
                  <div className="card">
                    <h2 className="card-title">
                      Step 2 — Review change for {friendlyEnvName(preview.environment.environment || preview.environment.name, preview.environment.display_label)}
                    </h2>
                    <div className="compare-grid">
                      <div className="gate-card">
                        <h3 style={{ marginTop: 0 }}>Version visitors see</h3>
                        <p>
                          <strong>Build:</strong> {preview.current.display_name || 'Not deployed yet'}
                        </p>
                        <p>
                          <strong>Digest:</strong> <CopyDigest value={preview.current.image_digest} />
                        </p>
                        <p>
                          <strong>Config:</strong> <code>{preview.current.configuration_version || 'None'}</code>
                        </p>
                        <p>
                          <strong>Schema version:</strong> v{preview.current.schema_version ?? '—'}
                        </p>
                        <p className="field-hint">
                          Last working version: {preview.last_good.release_id || 'None yet'}
                        </p>
                      </div>

                      <div className="gate-card">
                        <h3 style={{ marginTop: 0 }}>Proposed version</h3>
                        <p>
                          <strong>Build:</strong> {preview.proposed.display_name}
                        </p>
                        <p>
                          <strong>Digest:</strong> <CopyDigest value={preview.proposed.image_digest} />
                        </p>
                        <p>
                          <strong>Config:</strong> <code>{preview.proposed.configuration_version}</code>
                        </p>
                        <p>
                          <strong>Schema compatibility:</strong>{' '}
                          <StatusBadge status={preview.schema_compatible ? 'PASS' : 'FAIL'} />{' '}
                          <span className="field-hint">
                            (live DB v{preview.live_database_schema_version}, supports v
                            {preview.proposed.compatible_schema_range.join('–')})
                          </span>
                        </p>
                      </div>
                    </div>

                    <details>
                      <summary>Technical details (generation, fault policy, planned gates)</summary>
                      <p className="field-hint">
                        Expected generation: {preview.expected_generation} · Idempotency key:{' '}
                        <code>{deployIdemKey}</code> · Planned gates: {preview.gates_planned.join(' → ')}
                      </p>
                    </details>

                    <div className="action-row" style={{ marginTop: '1rem' }}>
                      <button type="button" className="btn" onClick={() => setDeployStep('select')}>
                        Back and edit
                      </button>
                      {canMutate && (!preview.environment.requires_admin || user.role === 'admin') ? (
                        <button
                          type="button"
                          className="btn btn-primary"
                          disabled={deployBusy || !preview.schema_compatible}
                          onClick={handleConfirmDeploy}
                        >
                          {deployBusy
                            ? 'Applying and verifying...'
                            : `Apply to ${friendlyEnvName(preview.environment.environment || preview.environment.name)}`}
                        </button>
                      ) : (
                        <span className="badge badge-neutral">Your role cannot apply updates to this target</span>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </div>
          )}

          {tab === 'releases' && !detailId && (
            <div>
              <div className="page-header">
                <div>
                  <h1 className="page-title">History — Updates and recoveries</h1>
                  <p className="page-subtitle">Paginated deployment audit trail across all environments.</p>
                </div>
              </div>
              <div className="card">
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>Release ID</th>
                        <th>Environment</th>
                        <th>Action</th>
                        <th>Status</th>
                        <th>Failing gate</th>
                        <th>Routed digest</th>
                      </tr>
                    </thead>
                    <tbody>
                      {releaseList.map((r) => (
                        <tr key={r.release_id}>
                          <td>
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => navigate('releases', r.release_id)}
                            >
                              {r.release_id}
                            </button>
                          </td>
                          <td>{friendlyEnvName(r.environment)}</td>
                          <td>{r.action}</td>
                          <td>
                            <StatusBadge status={r.status} verified={r.recovery_verified} />
                          </td>
                          <td>{r.failed_gate || '—'}</td>
                          <td className="mono">{shortDigest(r.routed_digest)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="action-row" style={{ marginTop: '1rem' }}>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={releaseOffset === 0}
                    onClick={() => void loadReleases(Math.max(0, releaseOffset - 10))}
                  >
                    Previous
                  </button>
                  <span className="field-hint">
                    Showing {releaseOffset + 1}–{Math.min(releaseTotal, releaseOffset + 10)} of {releaseTotal}
                  </span>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={releaseOffset + 10 >= releaseTotal}
                    onClick={() => void loadReleases(releaseOffset + 10)}
                  >
                    Next
                  </button>
                </div>
              </div>
            </div>
          )}

          {tab === 'releases' && detailId && selectedRelease && (
            <div>
              <div className="page-header">
                <div>
                  <h1 className="page-title">Release {selectedRelease.release.release_id}</h1>
                  <p className="page-subtitle">
                    Destination: <strong>{friendlyEnvName(selectedRelease.release.environment)}</strong> · Requested by{' '}
                    {selectedRelease.release.requested_by}
                  </p>
                </div>
                <div className="action-row">
                  <button type="button" className="btn btn-sm" onClick={() => navigate('releases')}>
                    Back to history
                  </button>
                  <a
                    className="btn btn-sm"
                    href={`/api/releases/${selectedRelease.release.release_id}/report`}
                    download={`${selectedRelease.release.release_id}-report.json`}
                  >
                    Download sanitized report
                  </a>
                </div>
              </div>

              {/* Outcome, Failing Gate, Exact Routed Revision, and Rollback Outcome ABOVE technical logs */}
              <div
                className={`alert ${
                  selectedRelease.release.status === 'SUCCEEDED'
                    ? 'alert-ok'
                    : selectedRelease.release.status === 'ROLLED_BACK' && selectedRelease.release.recovery_verified
                      ? 'alert-warn'
                      : 'alert-err'
                }`}
                role="status"
              >
                <div className="action-row" style={{ justifyContent: 'space-between' }}>
                  <div>
                    <strong>Status:</strong>{' '}
                    <StatusBadge
                      status={selectedRelease.release.status}
                      verified={selectedRelease.release.recovery_verified}
                    />
                    {selectedRelease.release.failed_gate && (
                      <span style={{ marginLeft: '0.75rem' }}>
                        <strong>Failed check:</strong> {selectedRelease.release.failed_gate}
                      </span>
                    )}
                  </div>
                  <div>
                    <strong>Version visitors see now:</strong>{' '}
                    <span>
                      {artifacts.find(
                        (a) =>
                          a.image_digest ===
                          (selectedRelease.routed_state?.routed_digest || selectedRelease.release.routed_digest)
                      )?.display_name || 'Current build'}
                    </span>{' '}
                    <CopyDigest
                      value={selectedRelease.routed_state?.routed_digest || selectedRelease.release.routed_digest}
                    />
                  </div>
                </div>
                {selectedRelease.release.rollback_reason && (
                  <p style={{ margin: '0.5rem 0 0' }}>
                    <strong>Recovery outcome:</strong> {selectedRelease.release.rollback_reason} (
                    {selectedRelease.release.recovery_verified
                      ? 'Verified externally: pre-existing item & new save succeeded'
                      : 'Recovery NOT verified'}
                    )
                  </p>
                )}
              </div>

              <div className="grid-2col-desktop">
                <section className="card">
                  <h2 className="card-title">Checks and gate results</h2>
                  <div className="gate-grid">
                    {selectedRelease.release.gates.map((g, idx) => (
                      <div key={idx} className="gate-card">
                        <div className="action-row" style={{ justifyContent: 'space-between' }}>
                          <strong>{g.gate}</strong>
                          <StatusBadge status={g.status} />
                        </div>
                        <p className="field-hint" style={{ marginBottom: 0 }}>
                          {g.detail} ({g.duration_ms} ms)
                        </p>
                      </div>
                    ))}
                  </div>
                </section>

                <aside className="card">
                  <h2 className="card-title">Revision identity and timings</h2>
                  <p>
                    <strong>Target digest:</strong> <CopyDigest value={selectedRelease.release.target_digest} />
                  </p>
                  <p>
                    <strong>Previous known-good:</strong>{' '}
                    <CopyDigest value={selectedRelease.release.previous_digest} />
                  </p>
                  <p>
                    <strong>Deploy duration:</strong>{' '}
                    {selectedRelease.release.timings.deploy_seconds ?? '—'} s
                  </p>
                  {selectedRelease.release.timings.detection_delay_seconds !== undefined && (
                    <p>
                      <strong>Detection delay:</strong>{' '}
                      {selectedRelease.release.timings.detection_delay_seconds} s
                    </p>
                  )}
                  {selectedRelease.release.timings.recovery_verification_seconds !== undefined && (
                    <p>
                      <strong>Recovery verification:</strong>{' '}
                      {selectedRelease.release.timings.recovery_verification_seconds} s
                    </p>
                  )}
                  {selectedRelease.release.smoke_record_id && (
                    <p className="field-hint">
                      Smoke check record (synthetic):{' '}
                      <code>{selectedRelease.release.smoke_record_id}</code>
                    </p>
                  )}

                  {rollbackPreview && canMutate && (
                    <div style={{ borderTop: '1px solid var(--border)', paddingTop: '0.75rem', marginTop: '0.75rem' }}>
                      <div className="action-row" style={{ justifyContent: 'space-between', marginBottom: '0.4rem' }}>
                        <h3 style={{ margin: 0, fontSize: '0.95rem' }}>Rollback review</h3>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => void loadReleaseDetail(selectedRelease.release.release_id)}
                        >
                          Refresh state
                        </button>
                      </div>
                      <p className="field-hint">
                        Target: {rollbackPreview.target_release_id || 'None'} · Schema:{' '}
                        {rollbackPreview.compatibility_reason} · Freshness: Gen {rollbackPreview.expected_generation}
                        {rollbackPreview.checked_at ? ` (${rollbackPreview.checked_at.slice(11, 19)}Z)` : ''}
                      </p>
                      {!rollbackPreview.schema_compatible && (
                        <div className="alert alert-err" role="status">
                          Rollback blocked: {rollbackPreview.compatibility_reason}
                        </div>
                      )}
                      {rollbackPreview.already_at_target && (
                        <p className="field-hint">
                          Environment is already serving this known-good target; rollback action is disabled.
                        </p>
                      )}
                      <div className="field" style={{ marginBottom: '0.6rem' }}>
                        <label htmlFor="rb-reason-input">Rollback reason</label>
                        <input
                          id="rb-reason-input"
                          value={rollbackReason}
                          onChange={(e) => setRollbackReason(e.target.value)}
                          placeholder="Reason for reverting to last working version"
                        />
                      </div>
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        disabled={
                          !rollbackPreview.schema_compatible ||
                          !rollbackPreview.target_release_id ||
                          Boolean(rollbackPreview.already_at_target) ||
                          !rollbackReason.trim()
                        }
                        onClick={() =>
                          void handleRollback(
                            selectedRelease.release.environment,
                            rollbackPreview.expected_generation
                          )
                        }
                      >
                        {rollbackPreview.already_at_target
                          ? 'Already serving target'
                          : `Roll back to ${shortDigest(rollbackPreview.target?.image_digest)}`}
                      </button>
                    </div>
                  )}
                </aside>
              </div>

              <details>
                <summary>Technical details: state timeline and sanitized logs</summary>
                <h3 style={{ fontSize: '0.95rem' }}>State timeline</h3>
                <ul>
                  {selectedRelease.events.map((ev) => (
                    <li key={ev.event_id} className="mono">
                      #{ev.seq} {ev.from_status || 'START'} → {ev.to_status}{' '}
                      {ev.gate_name ? `[${ev.gate_name}]` : ''} {ev.reason || ''}
                    </li>
                  ))}
                </ul>
                <h3 style={{ fontSize: '0.95rem' }}>Sanitized controller logs</h3>
                <pre className="mono" style={{ whiteSpace: 'pre-wrap' }}>
                  {selectedRelease.release.logs.map((l) => `${l.ts}  ${l.message}`).join('\n') || 'No log lines.'}
                </pre>
              </details>
            </div>
          )}

          {tab === 'environments' && (
            <div>
              <div className="page-header">
                <h1 className="page-title">Environments</h1>
              </div>
              <div className="card">
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>Environment</th>
                        <th>Target adapter</th>
                        <th>Generation</th>
                        <th>Active slot</th>
                        <th>Routed digest</th>
                      </tr>
                    </thead>
                    <tbody>
                      {overviewEnvs.map((env) => (
                        <tr key={env.environment}>
                          <td>
                            <strong>{friendlyEnvName(env.environment, env.display_label)}</strong>
                          </td>
                          <td>{env.target_type}</td>
                          <td>{env.generation}</td>
                          <td>{env.routed_state?.routed_slot || '—'}</td>
                          <td>
                            <CopyDigest value={env.routed_state?.routed_digest || env.healthy_digest} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}

          {tab === 'artifacts' && (
            <div>
              <div className="page-header">
                <h1 className="page-title">Artifacts — Immutable build catalog</h1>
              </div>
              {canMutate && (
                <section className="card">
                  <h2 className="card-title">Register immutable digest artifact</h2>
                  <form onSubmit={handleRegisterArtifact} className="compare-grid">
                    <div className="field">
                      <label htmlFor="art-id">Artifact ID</label>
                      <input
                        id="art-id"
                        value={newArt.artifact_id}
                        onChange={(e) => setNewArt({ ...newArt, artifact_id: e.target.value })}
                        placeholder="e.g. app-v2-patch"
                        required
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="art-name">Readable name</label>
                      <input
                        id="art-name"
                        value={newArt.display_name}
                        onChange={(e) => setNewArt({ ...newArt, display_name: e.target.value })}
                        placeholder="e.g. Service Request API v1.4"
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="art-digest">Registry manifest digest (sha256)</label>
                      <input
                        id="art-digest"
                        value={newArt.image_digest}
                        onChange={(e) => setNewArt({ ...newArt, image_digest: e.target.value })}
                        placeholder="sha256:64-hex-characters"
                        required
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="art-cfg">Configuration version</label>
                      <input
                        id="art-cfg"
                        value={newArt.configuration_version}
                        onChange={(e) => setNewArt({ ...newArt, configuration_version: e.target.value })}
                        required
                      />
                    </div>
                    <div>
                      <button type="submit" className="btn btn-primary">
                        Register artifact
                      </button>
                    </div>
                  </form>
                </section>
              )}
              <section className="card">
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>Build name</th>
                        <th>Digest</th>
                        <th>Config</th>
                        <th>Schema</th>
                        <th>Fault mode</th>
                      </tr>
                    </thead>
                    <tbody>
                      {artifacts.map((a) => (
                        <tr key={a.artifact_id}>
                          <td>
                            <strong>{a.display_name}</strong>
                            <div className="field-hint">{a.notes}</div>
                          </td>
                          <td>
                            <CopyDigest value={a.image_digest} />
                          </td>
                          <td>{a.configuration_version}</td>
                          <td>v{a.schema_version}</td>
                          <td>{a.fault_mode}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {selectedArtifact && (
                  <div className="alert alert-info" style={{ marginTop: '1rem' }}>
                    Viewing artifact <strong>{selectedArtifact.artifact_id}</strong> ({selectedArtifact.image_digest})
                  </div>
                )}
              </section>
            </div>
          )}

          {tab === 'operations' && (
            <div>
              <div className="page-header">
                <h1 className="page-title">Operations and reliability metrics</h1>
              </div>
              {opsSummary && (
                <section className="card">
                  <h2 className="card-title">
                    Release cohort summary ({String(opsSummary.cohort)} · N={String(opsSummary.total_releases)} releases)
                  </h2>
                  <p>
                    Succeeded: <strong>{String(opsSummary.succeeded)}</strong> · Auto-recovered (ROLLED_BACK):{' '}
                    <strong>{String(opsSummary.rolled_back)}</strong> · Failed/Recovery Failed:{' '}
                    <strong>{String(opsSummary.failed_or_recovery_failed)}</strong>
                  </p>
                  {user.role === 'admin' && (
                    <div className="action-row">
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={async () => {
                          const snap = await apiFetch<Record<string, unknown>>('/api/operations/backup', {
                            method: 'POST',
                          });
                          setBackupJson(JSON.stringify(snap, null, 2));
                        }}
                      >
                        Export control-state backup
                      </button>
                    </div>
                  )}
                  {backupJson && (
                    <details open>
                      <summary>Exported control-state snapshot</summary>
                      <pre className="mono" style={{ maxHeight: '220px', overflow: 'auto' }}>
                        {backupJson}
                      </pre>
                    </details>
                  )}
                </section>
              )}
            </div>
          )}

          {tab === 'settings' && (
            <div>
              <div className="page-header">
                <h1 className="page-title">Settings and operator accounts</h1>
              </div>
              <div className="card">
                <p>
                  Signed in as <strong>{user.username}</strong> with role <strong>{user.role}</strong>.
                </p>
                {user.role === 'admin' && (
                  <>
                    <h2 className="card-title">Provision operator or viewer account</h2>
                    <form
                      onSubmit={async (e) => {
                        e.preventDefault();
                        await apiFetch('/api/users', { method: 'POST', body: JSON.stringify(newUser) });
                        setNotice(`Created user ${newUser.username}`);
                        setNewUser({ username: '', password: '', role: 'operator' });
                        const r = await apiFetch<{ items: Array<User & { active: boolean; created_at: string }> }>(
                          '/api/users'
                        );
                        setUsersList(r.items);
                      }}
                      className="compare-grid"
                    >
                      <div className="field">
                        <label htmlFor="new-u-name">Username</label>
                        <input
                          id="new-u-name"
                          value={newUser.username}
                          onChange={(e) => setNewUser({ ...newUser, username: e.target.value })}
                          required
                        />
                      </div>
                      <div className="field">
                        <label htmlFor="new-u-pass">Password</label>
                        <input
                          id="new-u-pass"
                          type="password"
                          value={newUser.password}
                          onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
                          required
                        />
                      </div>
                      <div className="field">
                        <label htmlFor="new-u-role">Role</label>
                        <select
                          id="new-u-role"
                          value={newUser.role}
                          onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}
                        >
                          <option value="operator">operator</option>
                          <option value="viewer">viewer</option>
                          <option value="admin">admin</option>
                        </select>
                      </div>
                      <div style={{ alignSelf: 'end', marginBottom: '1rem' }}>
                        <button type="submit" className="btn btn-primary">
                          Create account
                        </button>
                      </div>
                    </form>
                    <ul>
                      {usersList.map((u) => (
                        <li key={u.user_id}>
                          {u.username} — <strong>{u.role}</strong>
                        </li>
                      ))}
                    </ul>
                  </>
                )}
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
export default App;
