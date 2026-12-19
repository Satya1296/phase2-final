import React, { useState, useEffect, useCallback } from 'react';
import {
  Award,
  Brain,
  Info,
  RefreshCw,
  ShieldAlert,
  TrendingUp,
  AlertCircle,
  GitBranch,
  Clock,
  Target,
} from 'lucide-react';
import { analyticsApi } from '../services/api';

const LEVEL_COLORS = {
  Strong: { bar: '#10b981', bg: 'rgba(16, 185, 129, 0.16)', text: '#34d399', border: 'rgba(16, 185, 129, 0.35)' },
  Good: { bar: '#06b6d4', bg: 'rgba(6, 182, 212, 0.16)', text: '#67e8f9', border: 'rgba(6, 182, 212, 0.35)' },
  Developing: { bar: '#f59e0b', bg: 'rgba(245, 158, 11, 0.16)', text: '#fbbf24', border: 'rgba(245, 158, 11, 0.35)' },
  Beginner: { bar: '#ef4444', bg: 'rgba(239, 68, 68, 0.16)', text: '#f87171', border: 'rgba(239, 68, 68, 0.35)' },
};

const TopicMasterySection = ({ compact = false }) => {
  const [data, setData] = useState(null);
  const [selectedTag, setSelectedTag] = useState(null);
  const [loading, setLoading] = useState(true);
  const [recomputing, setRecomputing] = useState(false);
  const [error, setError] = useState('');

  const loadMastery = useCallback(async (forceRecompute = false) => {
    if (forceRecompute) setRecomputing(true);
    else setLoading(true);
    setError('');
    try {
      const res = await analyticsApi.getTopicMastery(forceRecompute);
      setData(res);
      if (res.topics?.length > 0) {
        setSelectedTag((prev) =>
          prev && res.topics.some((t) => t.tag === prev) ? prev : res.topics[0].tag
        );
      }
    } catch (err) {
      const detail = err.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : err.message || 'Failed to load Topic Mastery scores.');
    } finally {
      setLoading(false);
      setRecomputing(false);
    }
  }, []);

  useEffect(() => {
    loadMastery(false);
  }, [loadMastery]);

  const activeTopic = data?.topics?.find((t) => t.tag === selectedTag) || data?.topics?.[0] || null;
  const visibleTopics = compact ? (data?.topics || []).slice(0, 10) : data?.topics || [];

  return (
    <div className="glass-panel" style={styles.panel}>
      <style>{`
        .tm-layout {
          display: grid;
          grid-template-columns: 1.25fr 1fr;
          gap: 1.2rem;
        }
        .tm-factors {
          display: grid;
          grid-template-columns: repeat(2, minmax(0, 1fr));
          gap: 0.7rem;
        }
        .tm-summary-grid {
          display: grid;
          grid-template-columns: repeat(3, minmax(0, 1fr));
          gap: 0.85rem;
        }
        @media (max-width: 1024px) {
          .tm-layout { grid-template-columns: 1fr; }
          .tm-summary-grid { grid-template-columns: 1fr; }
        }
        @media (max-width: 560px) {
          .tm-factors { grid-template-columns: 1fr; }
        }
      `}</style>

      {/* Header */}
      <div style={styles.headerRow}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.7rem' }}>
          <div style={styles.iconBox}>
            <Brain size={20} color="#a78bfa" />
          </div>
          <div>
            <h2 style={styles.title}>Topic Mastery Model (R2)</h2>
            <p style={styles.subtitle}>
              Weighted 0–100 mastery score per tag across Acceptance, Attempts Efficiency, Difficulty, and Recency.
            </p>
          </div>
        </div>
        <button
          onClick={() => loadMastery(true)}
          disabled={loading || recomputing}
          className="btn-secondary"
          style={{ padding: '0.45rem 0.85rem', fontSize: '0.82rem' }}
        >
          <RefreshCw size={14} className={recomputing ? 'spin' : ''} />
          <span>{recomputing ? 'Recomputing...' : 'Recompute Scores'}</span>
        </button>
      </div>

      {/* Formula & Level Legend */}
      <div style={styles.formulaBox}>
        <div style={{ display: 'flex', alignItems: 'flex-start', gap: '0.45rem', color: '#e0e7ff', fontSize: '0.8rem', fontWeight: '600' }}>
          <Info size={14} style={{ flexShrink: 0, marginTop: '2px' }} />
          <span>
            Formula ({data?.formula_version || 'r2-v1.0'}):{' '}
            <code style={styles.formulaCode}>
              Mastery = 0.35 × Acceptance + 0.25 × Attempts Efficiency + 0.20 × Difficulty + 0.20 × Recency
            </code>
          </span>
        </div>
        <div style={styles.legendRow}>
          {Object.entries(LEVEL_COLORS).map(([lvl, cfg]) => (
            <span
              key={lvl}
              style={{
                ...styles.legendPill,
                background: cfg.bg,
                color: cfg.text,
                borderColor: cfg.border,
              }}
            >
              {lvl}: {lvl === 'Beginner' ? '0–39' : lvl === 'Developing' ? '40–59' : lvl === 'Good' ? '60–79' : '80–100'}
            </span>
          ))}
        </div>
      </div>

      {loading && (
        <div style={styles.centerBox}>
          <RefreshCw size={22} color="#818cf8" className="spin" />
          <span style={{ color: '#cbd5e1', fontSize: '0.88rem' }}>Calculating per-tag mastery scores...</span>
        </div>
      )}

      {error && (
        <div style={styles.errorBox}>
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {!loading && !data?.has_data && (
        <div style={styles.emptyBox}>
          <Target size={28} color="#818cf8" />
          <div style={{ fontWeight: '700', color: '#f9fafb' }}>No Tagged Submission History Yet</div>
          <p style={{ color: '#9ca3af', fontSize: '0.85rem', maxWidth: '520px' }}>
            Sync your Codeforces submissions (or tagged platform submissions) to compute real 4-factor Topic Mastery scores.
          </p>
        </div>
      )}

      {!loading && data?.has_data && (
        <>
          {/* Strongest / Weakest / Needs Practice Summary */}
          <div className="tm-summary-grid">
            <div style={{ ...styles.summaryCard, borderColor: 'rgba(16,185,129,0.28)' }}>
              <div style={{ ...styles.summaryLabel, color: '#34d399' }}>
                <Award size={14} /> Strongest Topics
              </div>
              <div style={styles.pillWrap}>
                {(data.strongest_topics || []).slice(0, 3).map((t) => (
                  <button key={t.tag} onClick={() => setSelectedTag(t.tag)} style={styles.miniBtn}>
                    {t.display_name} ({t.mastery_score})
                  </button>
                ))}
              </div>
            </div>

            <div style={{ ...styles.summaryCard, borderColor: 'rgba(239,68,68,0.28)' }}>
              <div style={{ ...styles.summaryLabel, color: '#f87171' }}>
                <ShieldAlert size={14} /> Weakest Topics
              </div>
              <div style={styles.pillWrap}>
                {(data.weakest_topics || []).slice(0, 3).map((t) => (
                  <button key={t.tag} onClick={() => setSelectedTag(t.tag)} style={styles.miniBtn}>
                    {t.display_name} ({t.mastery_score})
                  </button>
                ))}
              </div>
            </div>

            <div style={{ ...styles.summaryCard, borderColor: 'rgba(245,158,11,0.28)' }}>
              <div style={{ ...styles.summaryLabel, color: '#fbbf24' }}>
                <TrendingUp size={14} /> Needs More Practice
              </div>
              <div style={styles.pillWrap}>
                {(data.needs_practice_topics || []).length > 0 ? (
                  data.needs_practice_topics.slice(0, 3).map((t) => (
                    <button key={t.tag} onClick={() => setSelectedTag(t.tag)} style={styles.miniBtn}>
                      {t.display_name} ({t.mastery_score})
                    </button>
                  ))
                ) : (
                  <span style={{ fontSize: '0.78rem', color: '#9ca3af' }}>All tracked tags are 60+!</span>
                )}
              </div>
            </div>
          </div>

          {/* Horizontal Bar Chart + Selected Tag 4-Factor Breakdown */}
          <div className="tm-layout">
            <div style={styles.barsPanel}>
              <div style={styles.subHeading}>Mastery Score by Tag (click any tag to inspect)</div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.45rem', maxHeight: compact ? '340px' : '500px', overflowY: 'auto', paddingRight: '0.25rem' }}>
                {visibleTopics.map((t) => {
                  const cfg = LEVEL_COLORS[t.mastery_level] || LEVEL_COLORS.Beginner;
                  const isSel = activeTopic?.tag === t.tag;
                  return (
                    <button
                      key={t.tag}
                      onClick={() => setSelectedTag(t.tag)}
                      style={{
                        ...styles.barRow,
                        ...(isSel ? styles.barRowActive : {}),
                      }}
                    >
                      <div style={styles.barMetaTop}>
                        <span style={{ color: '#f3f4f6', fontWeight: '600', fontSize: '0.84rem' }}>
                          {t.display_name}
                        </span>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem' }}>
                          <span style={{ fontSize: '0.72rem', color: '#9ca3af' }}>
                            {t.accepted_problems}/{t.unique_problems} probs · {t.confidence_level}
                          </span>
                          <span style={{ fontWeight: '800', color: cfg.text, fontSize: '0.84rem', fontFamily: 'var(--font-code)' }}>
                            {t.mastery_score}
                          </span>
                        </div>
                      </div>
                      <div style={styles.track}>
                        <div
                          style={{
                            width: `${Math.max(2, Math.min(100, t.mastery_score))}%`,
                            height: '100%',
                            background: cfg.bar,
                            borderRadius: '9999px',
                            transition: 'width 0.3s ease',
                          }}
                        />
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>

            {activeTopic && (() => {
              const cfg = LEVEL_COLORS[activeTopic.mastery_level] || LEVEL_COLORS.Beginner;
              return (
                <div style={styles.detailPanel}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '0.6rem', flexWrap: 'wrap' }}>
                    <div>
                      <h3 style={{ fontSize: '1.15rem', fontWeight: '800', color: '#f9fafb' }}>
                        {activeTopic.display_name}
                      </h3>
                      <div style={{ display: 'flex', gap: '0.4rem', marginTop: '0.25rem', flexWrap: 'wrap' }}>
                        <span style={{ ...styles.legendPill, background: cfg.bg, color: cfg.text, borderColor: cfg.border }}>
                          {activeTopic.mastery_level}
                        </span>
                        <span style={styles.metaChip}>Confidence: {activeTopic.confidence_level}</span>
                        <span style={styles.metaChip}>
                          <Clock size={11} /> Last: {activeTopic.last_activity_date || 'N/A'}
                        </span>
                      </div>
                    </div>
                    <div style={{ fontSize: '2rem', fontWeight: '800', color: cfg.text, fontFamily: 'var(--font-code)', lineHeight: 1 }}>
                      {activeTopic.mastery_score}
                      <span style={{ fontSize: '0.85rem', color: '#9ca3af' }}>/100</span>
                    </div>
                  </div>

                  <p style={{ fontSize: '0.82rem', color: '#cbd5e1', lineHeight: 1.45 }}>
                    {activeTopic.explanation}
                  </p>

                  {/* 4 Factor Cards */}
                  <div className="tm-factors">
                    <div style={styles.factorCard}>
                      <div style={styles.factorLabel}>Acceptance Performance (35%)</div>
                      <div style={styles.factorVal}>{activeTopic.acceptance_score} / 100</div>
                      <div style={styles.factorNote}>
                        {activeTopic.accepted_attempts}/{activeTopic.total_attempts} accepted · {activeTopic.accepted_problems}/{activeTopic.unique_problems} solved
                      </div>
                    </div>

                    <div style={styles.factorCard}>
                      <div style={styles.factorLabel}>Attempts Efficiency (25%)</div>
                      <div style={styles.factorVal}>{activeTopic.attempts_efficiency_score} / 100</div>
                      <div style={styles.factorNote}>
                        Avg before AC: {activeTopic.avg_attempts_before_ac ?? 'Unresolved'}
                      </div>
                    </div>

                    <div style={styles.factorCard}>
                      <div style={styles.factorLabel}>Difficulty Level (20%)</div>
                      <div style={styles.factorVal}>
                        {activeTopic.difficulty_score} / 100
                        {!activeTopic.difficulty_available && (
                          <span style={{ fontSize: '0.68rem', color: '#fbbf24', marginLeft: '0.35rem' }}>(fallback)</span>
                        )}
                      </div>
                      <div style={styles.factorNote}>{activeTopic.difficulty_note}</div>
                    </div>

                    <div style={styles.factorCard}>
                      <div style={styles.factorLabel}>Recency Decay (20%)</div>
                      <div style={styles.factorVal}>{activeTopic.recency_score} / 100</div>
                      <div style={styles.factorNote}>
                        45-day half-life from last activity ({activeTopic.last_activity_date || 'N/A'})
                      </div>
                    </div>
                  </div>

                  {activeTopic.github_only_solutions > 0 && (
                    <div style={styles.ghOnlyNote}>
                      <GitBranch size={13} />
                      <span>
                        {activeTopic.github_only_solutions} additional GitHub-only solution(s) recorded (shown separately; not counted as platform submissions).
                      </span>
                    </div>
                  )}

                  {activeTopic.history?.length > 1 && (
                    <div style={styles.historyBox}>
                      <div style={styles.subHeading}>Mastery History</div>
                      <div style={{ display: 'flex', gap: '0.45rem', flexWrap: 'wrap' }}>
                        {activeTopic.history.slice(-6).map((h) => (
                          <span key={h.date} style={styles.metaChip}>
                            {h.date}: <strong>{h.mastery_score}</strong>
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              );
            })()}
          </div>
        </>
      )}
    </div>
  );
};

const styles = {
  panel: {
    padding: '1.35rem 1.5rem',
    display: 'flex',
    flexDirection: 'column',
    gap: '1rem',
  },
  headerRow: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    flexWrap: 'wrap',
    gap: '0.75rem',
  },
  iconBox: {
    width: '40px',
    height: '40px',
    borderRadius: '10px',
    background: 'rgba(139, 92, 246, 0.16)',
    border: '1px solid rgba(139, 92, 246, 0.35)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
  },
  title: { fontSize: '1.18rem', fontWeight: '800', color: '#f9fafb' },
  subtitle: { fontSize: '0.82rem', color: '#9ca3af' },
  formulaBox: {
    padding: '0.75rem 1rem',
    borderRadius: '9px',
    background: 'rgba(15, 23, 42, 0.65)',
    border: '1px solid rgba(255,255,255,0.08)',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.5rem',
  },
  formulaCode: {
    fontFamily: 'var(--font-code)',
    fontSize: '0.76rem',
    color: '#c4b5fd',
  },
  legendRow: { display: 'flex', gap: '0.4rem', flexWrap: 'wrap' },
  legendPill: {
    fontSize: '0.7rem',
    fontWeight: '700',
    padding: '0.16rem 0.5rem',
    borderRadius: '9999px',
    border: '1px solid',
  },
  centerBox: { padding: '2rem', display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '0.6rem' },
  errorBox: {
    display: 'flex',
    alignItems: 'center',
    gap: '0.45rem',
    padding: '0.65rem 0.9rem',
    borderRadius: '8px',
    background: 'rgba(239,68,68,0.14)',
    border: '1px solid rgba(239,68,68,0.3)',
    color: '#f87171',
    fontSize: '0.84rem',
  },
  emptyBox: {
    padding: '2.2rem 1.5rem',
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    textAlign: 'center',
    gap: '0.45rem',
  },
  summaryCard: {
    padding: '0.8rem 0.95rem',
    borderRadius: '10px',
    background: 'rgba(15, 23, 42, 0.6)',
    border: '1px solid rgba(255,255,255,0.08)',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.5rem',
  },
  summaryLabel: {
    display: 'flex',
    alignItems: 'center',
    gap: '0.35rem',
    fontSize: '0.76rem',
    fontWeight: '700',
    textTransform: 'uppercase',
    letterSpacing: '0.04em',
  },
  pillWrap: { display: 'flex', gap: '0.35rem', flexWrap: 'wrap' },
  miniBtn: {
    padding: '0.2rem 0.5rem',
    fontSize: '0.74rem',
    borderRadius: '6px',
    background: 'rgba(255,255,255,0.05)',
    border: '1px solid rgba(255,255,255,0.1)',
    color: '#e2e8f0',
    cursor: 'pointer',
  },
  barsPanel: {
    padding: '0.95rem 1rem',
    borderRadius: '10px',
    background: 'rgba(15, 23, 42, 0.55)',
    border: '1px solid rgba(255,255,255,0.07)',
  },
  subHeading: {
    fontSize: '0.74rem',
    fontWeight: '700',
    textTransform: 'uppercase',
    letterSpacing: '0.04em',
    color: '#94a3b8',
    marginBottom: '0.6rem',
  },
  barRow: {
    width: '100%',
    padding: '0.5rem 0.6rem',
    borderRadius: '7px',
    background: 'transparent',
    border: '1px solid transparent',
    cursor: 'pointer',
    textAlign: 'left',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.3rem',
  },
  barRowActive: {
    background: 'rgba(99, 102, 241, 0.14)',
    borderColor: 'rgba(99, 102, 241, 0.4)',
  },
  barMetaTop: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    gap: '0.5rem',
  },
  track: {
    width: '100%',
    height: '8px',
    borderRadius: '9999px',
    background: 'rgba(255,255,255,0.07)',
    overflow: 'hidden',
  },
  detailPanel: {
    padding: '1.05rem 1.15rem',
    borderRadius: '10px',
    background: 'rgba(15, 23, 42, 0.7)',
    border: '1px solid rgba(255,255,255,0.08)',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.85rem',
  },
  metaChip: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '0.28rem',
    fontSize: '0.72rem',
    color: '#cbd5e1',
    padding: '0.16rem 0.5rem',
    borderRadius: '9999px',
    background: 'rgba(255,255,255,0.05)',
    border: '1px solid rgba(255,255,255,0.09)',
  },
  factorCard: {
    padding: '0.7rem 0.85rem',
    borderRadius: '8px',
    background: 'rgba(255,255,255,0.03)',
    border: '1px solid rgba(255,255,255,0.07)',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.2rem',
  },
  factorLabel: { fontSize: '0.72rem', color: '#94a3b8', fontWeight: '600' },
  factorVal: { fontSize: '1.05rem', fontWeight: '800', color: '#f9fafb', fontFamily: 'var(--font-code)' },
  factorNote: { fontSize: '0.72rem', color: '#9ca3af', lineHeight: 1.35 },
  ghOnlyNote: {
    display: 'flex',
    alignItems: 'center',
    gap: '0.4rem',
    fontSize: '0.76rem',
    color: '#a5b4fc',
    padding: '0.45rem 0.7rem',
    borderRadius: '6px',
    background: 'rgba(99, 102, 241, 0.1)',
    border: '1px solid rgba(99, 102, 241, 0.25)',
  },
  historyBox: {
    paddingTop: '0.5rem',
    borderTop: '1px solid rgba(255,255,255,0.07)',
  },
};

export default TopicMasterySection;
