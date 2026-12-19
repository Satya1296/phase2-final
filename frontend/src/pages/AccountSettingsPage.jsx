import React, { useState } from 'react';
import {
  Settings,
  ShieldCheck,
  Trash2,
  AlertTriangle,
  Lock,
  User as UserIcon,
  Mail,
  Calendar,
  KeyRound,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { accountApi } from '../services/api';

const AccountSettingsPage = () => {
  const { user, clearClientSession } = useAuth();

  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [ackChecked, setAckChecked] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState('');

  const handleDeleteAccount = async (e) => {
    e.preventDefault();
    setError('');

    if (!ackChecked) {
      setError('Please acknowledge that account deletion is permanent.');
      return;
    }
    if (confirmation.trim() !== 'DELETE') {
      setError('Please type DELETE in uppercase to confirm permanent erasure.');
      return;
    }
    if (!password) {
      setError('Please enter your current password to confirm.');
      return;
    }

    setDeleting(true);
    try {
      await accountApi.deleteAccount(password, confirmation.trim());
      // Only clear client state and redirect to login after backend deletion succeeds
      clearClientSession();
    } catch (err) {
      const detail = err.response?.data?.detail;
      setError(
        typeof detail === 'string'
          ? detail
          : err.message || 'Account deletion failed. Your account was not removed.'
      );
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div style={styles.container}>
      {/* Header Banner */}
      <div className="glass-panel" style={styles.headerBanner}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.85rem' }}>
          <div style={styles.iconBox}>
            <Settings size={24} color="#818cf8" />
          </div>
          <div>
            <h1 style={styles.title}>Account Settings</h1>
            <p style={styles.subtitle}>
              Manage your authenticated profile, session security, and permanent data controls.
            </p>
          </div>
        </div>
        <div style={styles.securityBadge}>
          <ShieldCheck size={15} color="#34d399" />
          <span>Protected Session Active</span>
        </div>
      </div>

      {/* Account Information Card */}
      <div className="glass-panel" style={styles.card}>
        <h2 style={styles.sectionTitle}>Authenticated Account Information</h2>
        <div style={styles.infoGrid}>
          <div style={styles.infoItem}>
            <UserIcon size={16} color="#94a3b8" />
            <div>
              <div style={styles.infoLabel}>Username</div>
              <div style={styles.infoValue}>{user?.username || '—'}</div>
            </div>
          </div>

          <div style={styles.infoItem}>
            <Mail size={16} color="#94a3b8" />
            <div>
              <div style={styles.infoLabel}>Email</div>
              <div style={styles.infoValue}>{user?.email || '—'}</div>
            </div>
          </div>

          <div style={styles.infoItem}>
            <KeyRound size={16} color="#94a3b8" />
            <div>
              <div style={styles.infoLabel}>User ID</div>
              <div style={{ ...styles.infoValue, fontFamily: 'var(--font-code)', fontSize: '0.82rem' }}>
                {user?.id || '—'}
              </div>
            </div>
          </div>

          <div style={styles.infoItem}>
            <Calendar size={16} color="#94a3b8" />
            <div>
              <div style={styles.infoLabel}>Account Created</div>
              <div style={styles.infoValue}>
                {user?.created_at
                  ? new Date(user.created_at).toLocaleDateString()
                  : '—'}
              </div>
            </div>
          </div>
        </div>

        <div style={styles.securityNote}>
          <Lock size={15} color="#38bdf8" />
          <span>
            Access tokens expire within 30 minutes and rotate automatically via an{' '}
            <code>HttpOnly</code> refresh cookie (never stored in <code>localStorage</code>).
            Passwords require at least 8 characters with both a letter and a digit.
          </span>
        </div>
      </div>

      {/* Danger Zone: Delete Account */}
      <div className="glass-panel" style={styles.dangerCard}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.6rem' }}>
          <AlertTriangle size={20} color="#f87171" />
          <h2 style={{ ...styles.sectionTitle, color: '#fca5a5' }}>Danger Zone — Delete Account</h2>
        </div>

        <p style={styles.dangerDesc}>
          Deleting your account permanently removes your CodeRecall AI profile, linked platform
          connections (Codeforces, LeetCode, CodeChef, AtCoder, GitHub), synced submissions,
          uploaded source code, ChromaDB vectors, sync history, practice plans, topic mastery
          scores, analytics data, and all active sessions. <strong>This action cannot be undone.</strong>
        </p>

        <form onSubmit={handleDeleteAccount} style={styles.form}>
          {error && (
            <div style={styles.errorAlert}>
              <AlertTriangle size={16} />
              <span>{error}</span>
            </div>
          )}

          <div style={styles.field}>
            <label style={styles.label}>Current Password</label>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Enter your current password"
              autoComplete="current-password"
              className="input-field"
              style={{ maxWidth: '380px' }}
              required
            />
          </div>

          <div style={styles.field}>
            <label style={styles.label}>
              Type <code>DELETE</code> to confirm permanent erasure
            </label>
            <input
              type="text"
              value={confirmation}
              onChange={(e) => setConfirmation(e.target.value)}
              placeholder="DELETE"
              className="input-field"
              style={{ maxWidth: '380px' }}
              required
            />
          </div>

          <label style={styles.checkboxRow}>
            <input
              type="checkbox"
              checked={ackChecked}
              onChange={(e) => setAckChecked(e.target.checked)}
            />
            <span>
              I understand that all of my submissions, vectors, sync history, analytics, and linked
              platform data stored by CodeRecall AI will be permanently deleted.
            </span>
          </label>

          <div>
            <button
              type="submit"
              disabled={deleting}
              style={{
                ...styles.deleteBtn,
                opacity: deleting ? 0.65 : 1,
                cursor: deleting ? 'not-allowed' : 'pointer',
              }}
            >
              <Trash2 size={16} />
              <span>{deleting ? 'Deleting Account...' : 'Delete My Account Permanently'}</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};

const styles = {
  container: {
    padding: '1.75rem',
    maxWidth: '960px',
    margin: '0 auto',
    display: 'flex',
    flexDirection: 'column',
    gap: '1.25rem',
  },
  headerBanner: {
    padding: '1.35rem 1.75rem',
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    flexWrap: 'wrap',
    gap: '1rem',
  },
  iconBox: {
    width: '44px',
    height: '44px',
    borderRadius: '10px',
    background: 'rgba(99, 102, 241, 0.14)',
    border: '1px solid rgba(99, 102, 241, 0.3)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
  },
  title: {
    fontSize: '1.5rem',
    fontWeight: '700',
    color: '#f9fafb',
  },
  subtitle: {
    fontSize: '0.84rem',
    color: '#9ca3af',
    marginTop: '0.2rem',
  },
  securityBadge: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '0.4rem',
    fontSize: '0.78rem',
    fontWeight: '600',
    color: '#34d399',
    background: 'rgba(16, 185, 129, 0.12)',
    border: '1px solid rgba(16, 185, 129, 0.3)',
    padding: '0.35rem 0.7rem',
    borderRadius: '999px',
  },
  card: {
    padding: '1.4rem 1.6rem',
    display: 'flex',
    flexDirection: 'column',
    gap: '1rem',
  },
  sectionTitle: {
    fontSize: '1.05rem',
    fontWeight: '700',
    color: '#f3f4f6',
  },
  infoGrid: {
    display: 'grid',
    gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))',
    gap: '0.9rem',
  },
  infoItem: {
    display: 'flex',
    alignItems: 'flex-start',
    gap: '0.6rem',
    padding: '0.75rem',
    borderRadius: '8px',
    background: 'rgba(255,255,255,0.03)',
    border: '1px solid rgba(255,255,255,0.06)',
  },
  infoLabel: {
    fontSize: '0.72rem',
    color: '#94a3b8',
    textTransform: 'uppercase',
    letterSpacing: '0.04em',
  },
  infoValue: {
    fontSize: '0.9rem',
    fontWeight: '600',
    color: '#f3f4f6',
    marginTop: '0.15rem',
    wordBreak: 'break-all',
  },
  securityNote: {
    display: 'flex',
    alignItems: 'flex-start',
    gap: '0.55rem',
    padding: '0.75rem 0.9rem',
    borderRadius: '8px',
    background: 'rgba(56, 189, 248, 0.08)',
    border: '1px solid rgba(56, 189, 248, 0.25)',
    color: '#cbd5e1',
    fontSize: '0.8rem',
    lineHeight: 1.45,
  },
  dangerCard: {
    padding: '1.4rem 1.6rem',
    border: '1px solid rgba(239, 68, 68, 0.35)',
    background: 'rgba(127, 29, 29, 0.12)',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.9rem',
  },
  dangerDesc: {
    fontSize: '0.84rem',
    color: '#e5e7eb',
    lineHeight: 1.5,
  },
  form: {
    display: 'flex',
    flexDirection: 'column',
    gap: '0.85rem',
    marginTop: '0.25rem',
  },
  field: {
    display: 'flex',
    flexDirection: 'column',
    gap: '0.35rem',
  },
  label: {
    fontSize: '0.8rem',
    fontWeight: '600',
    color: '#e2e8f0',
  },
  checkboxRow: {
    display: 'flex',
    alignItems: 'flex-start',
    gap: '0.55rem',
    fontSize: '0.8rem',
    color: '#d1d5db',
    cursor: 'pointer',
    lineHeight: 1.4,
  },
  errorAlert: {
    display: 'flex',
    alignItems: 'center',
    gap: '0.5rem',
    padding: '0.7rem 0.9rem',
    borderRadius: '8px',
    background: 'rgba(239, 68, 68, 0.18)',
    border: '1px solid rgba(239, 68, 68, 0.45)',
    color: '#fecaca',
    fontSize: '0.82rem',
  },
  deleteBtn: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '0.5rem',
    padding: '0.65rem 1.15rem',
    borderRadius: '8px',
    border: '1px solid rgba(239, 68, 68, 0.6)',
    background: 'rgba(220, 38, 38, 0.85)',
    color: '#fff',
    fontWeight: '600',
    fontSize: '0.85rem',
  },
};

export default AccountSettingsPage;
