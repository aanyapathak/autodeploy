import { useState } from 'react';

export function shortDigest(digest: string | null | undefined): string {
  if (!digest) return 'None';
  if (digest.length <= 20) return digest;
  return `${digest.slice(0, 14)}...${digest.slice(-6)}`;
}

export function friendlyEnvName(name: string, label?: string): string {
  if (name === 'test-site') return 'Test site';
  if (name === 'staging') return 'Staging';
  if (name === 'demo-ecs') return 'Demo (AWS ECS)';
  return label || name;
}

export function StatusBadge({ status, verified }: { status: string | null | undefined; verified?: boolean | null }) {
  const s = (status || 'UNVERIFIED').toUpperCase();
  let cls = 'badge-neutral';
  if (s === 'SUCCEEDED' || s === 'PASS') {
    cls = 'badge-ok';
  } else if (s === 'ROLLED_BACK') {
    cls = verified === false ? 'badge-err' : 'badge-warn';
  } else if (s === 'FAILED' || s === 'RECOVERY_FAILED' || s === 'FAIL') {
    cls = 'badge-err';
  } else if (s === 'DEPLOYING' || s === 'VERIFYING' || s === 'ROLLING_BACK' || s === 'VALIDATING') {
    cls = 'badge-warn';
  }
  return <span className={`badge ${cls}`}>{s}</span>;
}

export function CopyDigest({ value, label }: { value: string | null | undefined; label?: string }) {
  const [copied, setCopied] = useState(false);
  if (!value) return <span className="mono">None</span>;

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };

  return (
    <span className="digest-row">
      <code className="mono" title={value}>
        {label || shortDigest(value)}
      </code>
      <button type="button" className="btn btn-sm" onClick={handleCopy} aria-label={`Copy ${value}`}>
        {copied ? 'Copied' : 'Copy'}
      </button>
    </span>
  );
}
