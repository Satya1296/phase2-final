import React, { useState, useEffect, useCallback } from 'react';
import {
  ChevronDown,
  ChevronUp,
  Code2,
  ExternalLink,
  Info,
  Lightbulb,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  AlertTriangle,
} from 'lucide-react';
import { analyticsApi } from '../services/api';

const CONFIDENCE_STYLE = {
  high: { bg: 'rgba(16, 185, 129, 0.16)', color: '#34d399', border: 'rgba(16, 185, 129, 0.35)', label: 'High Confidence' },
  medium: { bg: 'rgba(6, 182, 212, 0.16)', color: '#67e8f9', border: 'rgba(6, 182, 212, 0.35)', label: 'Medium Confidence' },
  low: { bg: 'rgba(245, 158, 11, 0.16)', color: '#fbbf24', border: 'rgba(245, 158, 11, 0.35)', label: 'Low Confidence' },
  insufficient: { bg: 'rgba(100, 116, 139, 0.16)', color: '#94a3b8', border: 'rgba(100, 116, 139, 0.3)', label: 'Insufficient Code' },
};

const AlgorithmApproachesSection = () => {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const [expanded, setExpanded] = useState({});
  const [showAllInsufficient, setShowAllInsufficient] = useState(false);

  const loadApproaches = useCallback(async (forceRefresh = false) => {
    if (forceRefresh) setRefreshing(true);
    else setLoading(true);
    setError('');
    try {
      const res = await analyticsApi.getApproachesSummary(forceRefresh);
      setData(res);
      // Auto-expand top analysed algorithm card so user immediately sees rich details
      const firstAnalysed = (res.algorithms || []).find((a) => a.analysed_problems_count > 0);
      if (firstAnalysed && !forceRefresh) {
        setExpanded((prev) => ({ ...prev, [firstAnalysed.algorithm]: true }));
      }
    } catch (err) {
      const detail = err.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : err.message || 'Failed to load algorithm approach analysis.');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadApproaches(false);
  }, [loadApproaches]);

  const toggleExpand = (algoName) => {
    setExpanded((prev) => ({ ...prev, [algoName]: !prev[algoName] }));
  };

  const analysedAlgos = (data?.algorithms || []).filter((a) => a.analysed_problems_count > 0);
  const insufficientAlgos = (data?.algorithms || []).filter((a) => a.analysed_problems_count === 0 && a.algorithm !== 'Unclassified');

  return (
    <div className="glass-panel" style={styles.sectionPanel}>
      <style>{`
        .ap-grid {
          display: grid;
          grid-template-columns: repeat(2, minmax(0, 1fr));
          gap: 1rem;
        }
        @media (max-width: 980px) {
          .ap-grid { grid-template-columns: 1fr; }
        }
      `}</style>

      {/* Header */}
      <div style={styles.headerRow}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.7rem' }}>
          <div style={styles.iconBox}>
            <Code2 size={20} color="#67e8f9" />
          </div>
          <div>
            <h2 style={styles.title}>How You Solve Problems</h2>
            <p style={styles.subtitle}>
              My Algorithm Approach Patterns — detected strictly from your submitted source code.
            </p>
          </div>
        </div>

        <button
          onClick={() => loadApproaches(true)}
          disabled={loading || refreshing}
          className="btn-secondary"
          style={{ padding: '0.45rem 0.85rem', fontSize: '0.82rem' }}
        >
          <RefreshCw size={14} className={refreshing ? 'spin' : ''} />
          <span>{refreshing ? 'Refreshing...' : 'Re-analyse Code'}</span>
        </button>
      </div>

      {loading && (
        <div style={styles.stateBox}>
          <RefreshCw size={22} color="#818cf8" className="spin" />
          <span style={{ color: '#cbd5e1', fontSize: '0.88rem' }}>
            Inspecting your submitted source code patterns...
          </span>
        </div>
      )}

      {error && (
        <div style={styles.errorBox}>
          <AlertTriangle size={16} />
          <span>{error}</span>
        </div>
      )}

      {!loading && data && (
        <>
          {/* Source-code Coverage Summary */}
          <div style={styles.coverageBar}>
            <div style={styles.coverageStats}>
              <span style={{ color: '#e2e8f0', fontWeight: '700', fontSize: '0.85rem' }}>
                Source Code Analysed: {data.total_solved_with_source_code} / {data.total_unique_solved} unique solved problems
              </span>
              <span style={{ color: '#9ca3af', fontSize: '0.78rem' }}>
                {data.total_solved_without_source_code} solved without attached source code
              </span>
            </div>
            <div style={styles.track}>
              <div
                style={{
                  ...styles.fill,
                  width: `${
                    data.total_unique_solved > 0
                      ? Math.min(100, Math.round((data.total_solved_with_source_code / data.total_unique_solved) * 100))
                      : 0
                  }%`,
                  background: 'linear-gradient(90deg, #06b6d4, #6366f1)',
                }}
              />
            </div>
            <p style={styles.noticeLine}>
              <Info size={13} style={{ flexShrink: 0, marginTop: '2px' }} />
              <span>{data.notice}</span>
            </p>
          </div>

          {/* Insufficient Source Code State */}
          {!data.has_source_code && (
            <div style={styles.emptyCodeBox}>
              <AlertTriangle size={26} color="#fbbf24" />
              <div style={{ fontWeight: '700', color: '#f9fafb', fontSize: '1rem' }}>
                Insufficient Source Code for Approach Analysis
              </div>
              <p style={{ color: '#9ca3af', fontSize: '0.85rem', maxWidth: '580px' }}>
                Your submissions are currently metadata-only. We never guess approaches from problem tags alone.
                Upload source code in <strong>My Submissions</strong>, connect a GitHub repository in{' '}
                <strong>My Profiles</strong>, or sync with Codeforces API keys to see how you solve problems.
              </p>
            </div>
          )}

          {/* Observed Coding Habits */}
          {data.coding_habits?.length > 0 && (
            <div style={styles.habitsBox}>
              <div style={styles.habitsTitle}>
                <Sparkles size={15} color="#a5b4fc" />
                <span>Your Coding Habits</span>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.4rem' }}>
                {data.coding_habits.map((h, i) => (
                  <div key={i} style={styles.habitRow}>
                    <ShieldCheck size={14} color="#34d399" style={{ flexShrink: 0, marginTop: '2px' }} />
                    <div>
                      <span style={{ color: '#f1f5f9', fontWeight: '600', fontSize: '0.84rem' }}>
                        {h.observation}
                      </span>{' '}
                      <span style={{ color: '#94a3b8', fontSize: '0.78rem' }}>({h.evidence})</span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Analysed Algorithm Cards */}
          {analysedAlgos.length > 0 && (
            <div className="ap-grid">
              {analysedAlgos.map((algo) => {
                const isOpen = !!expanded[algo.algorithm];
                const conf = CONFIDENCE_STYLE[algo.confidence_level] || CONFIDENCE_STYLE.low;
                const maxAppCount = Math.max(...(algo.approaches || []).map((a) => a.count || 0), 1);

                return (
                  <div key={algo.algorithm} style={styles.algoCard}>
                    <div style={styles.cardHeader}>
                      <div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', flexWrap: 'wrap' }}>
                          <h3 style={styles.algoName}>{algo.algorithm}</h3>
                          <span
                            style={{
                              ...styles.confBadge,
                              background: conf.bg,
                              color: conf.color,
                              borderColor: conf.border,
                            }}
                          >
                            {conf.label}
                          </span>
                        </div>
                        <div style={styles.algoMeta}>
                          {algo.analysed_problems_count} analysed · {algo.total_unique_solved} total solved
                          {algo.missing_code_count > 0 ? ` · ${algo.missing_code_count} missing code` : ''}
                        </div>
                      </div>

                      <button
                        onClick={() => toggleExpand(algo.algorithm)}
                        style={styles.expandBtn}
                        aria-expanded={isOpen}
                      >
                        <span>{isOpen ? 'Hide' : 'Details'}</span>
                        {isOpen ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
                      </button>
                    </div>

                    <div style={styles.topApproachBox}>
                      <div style={{ fontSize: '0.7rem', color: '#94a3b8', textTransform: 'uppercase', letterSpacing: '0.05em', fontWeight: '700' }}>
                        Most Frequently Detected Approach
                      </div>
                      <div style={styles.topApproachName}>
                        {algo.most_used_approach}
                        <span style={styles.topApproachStat}>
                          {algo.most_used_count}/{algo.analysed_problems_count} ({algo.most_used_percentage}%)
                        </span>
                      </div>
                      <p style={styles.explanationText}>{algo.explanation}</p>
                    </div>

                    {/* Approach Distribution Mini Bar Chart */}
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.42rem' }}>
                      {(algo.approaches || []).slice(0, isOpen ? 20 : 4).map((ap) => (
                        <div key={ap.approach} style={styles.distRow}>
                          <div style={styles.distLabel} title={ap.approach}>
                            {ap.approach}
                            {ap.confidence === 'inferred' && (
                              <span style={styles.inferredTag}>inferred</span>
                            )}
                          </div>
                          <div style={{ ...styles.track, height: '9px' }}>
                            <div
                              style={{
                                ...styles.fill,
                                width: `${Math.max(4, Math.round((ap.count / maxAppCount) * 100))}%`,
                                background:
                                  ap.confidence === 'confirmed'
                                    ? 'linear-gradient(90deg, #6366f1, #06b6d4)'
                                    : '#f59e0b',
                              }}
                            />
                          </div>
                          <div style={styles.distVal}>
                            {ap.count} ({ap.percentage}%)
                          </div>
                        </div>
                      ))}
                    </div>

                    {/* Expandable Details */}
                    {isOpen && (
                      <div style={styles.detailsPane}>
                        {algo.typical_pattern_steps?.length > 0 && (
                          <div>
                            <div style={styles.subHeading}>Typical Pattern Applied</div>
                            <ol style={styles.stepsList}>
                              {algo.typical_pattern_steps.map((st, idx) => (
                                <li key={idx}>{st}</li>
                              ))}
                            </ol>
                          </div>
                        )}

                        {algo.example_submissions?.length > 0 && (
                          <div>
                            <div style={styles.subHeading}>Example Submissions</div>
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '0.35rem' }}>
                              {algo.example_submissions.map((ex, idx) => (
                                <div key={`${ex.submission_id}-${idx}`} style={styles.exampleRow}>
                                  <a
                                    href={ex.submission_url || ex.problem_url}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    style={styles.exampleLink}
                                  >
                                    {ex.problem_title} ({ex.problem_id})
                                    <ExternalLink size={12} style={{ marginLeft: '0.3rem', verticalAlign: 'middle' }} />
                                  </a>
                                  <span style={styles.exampleMeta}>
                                    {ex.platform} · {ex.language} · {ex.confidence}
                                  </span>
                                </div>
                              ))}
                            </div>
                          </div>
                        )}

                        <div style={styles.suggestionBox}>
                          <Lightbulb size={14} color="#fbbf24" style={{ flexShrink: 0, marginTop: '2px' }} />
                          <span>{algo.suggestion}</span>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {/* Algorithms with insufficient source-code evidence */}
          {insufficientAlgos.length > 0 && (
            <div style={styles.insuffPanel}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem' }}>
                <span style={{ fontSize: '0.84rem', fontWeight: '700', color: '#cbd5e1' }}>
                  Algorithms Lacking Source Code ({insufficientAlgos.length})
                </span>
                {insufficientAlgos.length > 6 && (
                  <button
                    onClick={() => setShowAllInsufficient((s) => !s)}
                    style={styles.textBtn}
                  >
                    {showAllInsufficient ? 'Show less' : 'Show all'}
                  </button>
                )}
              </div>
              <div style={{ display: 'flex', gap: '0.45rem', flexWrap: 'wrap' }}>
                {(showAllInsufficient ? insufficientAlgos : insufficientAlgos.slice(0, 6)).map((a) => (
                  <span key={a.algorithm} style={styles.insuffChip}>
                    {a.algorithm} ({a.total_unique_solved} solved · 0 with code)
                  </span>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
};

const styles = {
  sectionPanel: {
    padding: '1.4rem 1.55rem',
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
    background: 'rgba(6, 182, 212, 0.14)',
    border: '1px solid rgba(6, 182, 212, 0.3)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
  },
  title: {
    fontSize: '1.18rem',
    fontWeight: '800',
    color: '#f9fafb',
  },
  subtitle: {
    fontSize: '0.82rem',
    color: '#9ca3af',
  },
  stateBox: {
    padding: '2rem',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '0.7rem',
  },
  errorBox: {
    background: 'rgba(239, 68, 68, 0.14)',
    border: '1px solid rgba(239, 68, 68, 0.3)',
    color: '#f87171',
    padding: '0.65rem 0.9rem',
    borderRadius: '8px',
    fontSize: '0.84rem',
    display: 'flex',
    alignItems: 'center',
    gap: '0.5rem',
  },
  coverageBar: {
    padding: '0.9rem 1rem',
    borderRadius: '10px',
    background: 'rgba(15, 23, 42, 0.65)',
    border: '1px solid rgba(255, 255, 255, 0.07)',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.45rem',
  },
  coverageStats: {
    display: 'flex',
    justifyContent: 'space-between',
    flexWrap: 'wrap',
    gap: '0.4rem',
  },
  track: {
    width: '100%',
    height: '8px',
    borderRadius: '9999px',
    background: 'rgba(255, 255, 255, 0.07)',
    overflow: 'hidden',
  },
  fill: {
    height: '100%',
    borderRadius: '9999px',
    transition: 'width 0.35s ease',
  },
  noticeLine: {
    display: 'flex',
    alignItems: 'flex-start',
    gap: '0.4rem',
    fontSize: '0.76rem',
    color: '#94a3b8',
    lineHeight: 1.4,
  },
  emptyCodeBox: {
    padding: '2rem 1.5rem',
    borderRadius: '10px',
    background: 'rgba(245, 158, 11, 0.08)',
    border: '1px solid rgba(245, 158, 11, 0.25)',
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    textAlign: 'center',
    gap: '0.5rem',
  },
  habitsBox: {
    padding: '0.95rem 1.1rem',
    borderRadius: '10px',
    background: 'rgba(99, 102, 241, 0.1)',
    border: '1px solid rgba(99, 102, 241, 0.25)',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.5rem',
  },
  habitsTitle: {
    display: 'flex',
    alignItems: 'center',
    gap: '0.4rem',
    fontSize: '0.85rem',
    fontWeight: '700',
    color: '#c7d2fe',
  },
  habitRow: {
    display: 'flex',
    alignItems: 'flex-start',
    gap: '0.45rem',
    lineHeight: 1.4,
  },
  algoCard: {
    padding: '1.1rem 1.2rem',
    borderRadius: '12px',
    background: 'rgba(15, 23, 42, 0.72)',
    border: '1px solid rgba(255, 255, 255, 0.08)',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.75rem',
  },
  cardHeader: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
    gap: '0.5rem',
  },
  algoName: {
    fontSize: '1.02rem',
    fontWeight: '700',
    color: '#f9fafb',
  },
  algoMeta: {
    fontSize: '0.76rem',
    color: '#9ca3af',
    marginTop: '0.15rem',
  },
  confBadge: {
    fontSize: '0.67rem',
    fontWeight: '700',
    padding: '0.15rem 0.5rem',
    borderRadius: '9999px',
    border: '1px solid',
    textTransform: 'uppercase',
    letterSpacing: '0.03em',
  },
  expandBtn: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '0.25rem',
    fontSize: '0.76rem',
    fontWeight: '600',
    color: '#a5b4fc',
    background: 'rgba(99, 102, 241, 0.12)',
    border: '1px solid rgba(99, 102, 241, 0.25)',
    borderRadius: '6px',
    padding: '0.28rem 0.55rem',
    cursor: 'pointer',
    flexShrink: 0,
  },
  topApproachBox: {
    padding: '0.7rem 0.85rem',
    borderRadius: '8px',
    background: 'rgba(255, 255, 255, 0.03)',
    border: '1px solid rgba(255, 255, 255, 0.06)',
  },
  topApproachName: {
    fontSize: '0.94rem',
    fontWeight: '700',
    color: '#e0e7ff',
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    gap: '0.5rem',
    flexWrap: 'wrap',
    marginTop: '0.15rem',
  },
  topApproachStat: {
    fontSize: '0.76rem',
    color: '#34d399',
    fontFamily: 'var(--font-code)',
  },
  explanationText: {
    fontSize: '0.8rem',
    color: '#cbd5e1',
    marginTop: '0.25rem',
    lineHeight: 1.4,
  },
  distRow: {
    display: 'grid',
    gridTemplateColumns: '155px 1fr 78px',
    alignItems: 'center',
    gap: '0.55rem',
  },
  distLabel: {
    fontSize: '0.76rem',
    color: '#cbd5e1',
    whiteSpace: 'nowrap',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    display: 'flex',
    alignItems: 'center',
    gap: '0.3rem',
  },
  inferredTag: {
    fontSize: '0.6rem',
    color: '#fbbf24',
    background: 'rgba(245, 158, 11, 0.14)',
    padding: '0.05rem 0.3rem',
    borderRadius: '3px',
  },
  distVal: {
    fontSize: '0.74rem',
    color: '#94a3b8',
    textAlign: 'right',
    fontFamily: 'var(--font-code)',
  },
  detailsPane: {
    display: 'flex',
    flexDirection: 'column',
    gap: '0.7rem',
    paddingTop: '0.65rem',
    borderTop: '1px solid rgba(255, 255, 255, 0.08)',
  },
  subHeading: {
    fontSize: '0.74rem',
    fontWeight: '700',
    textTransform: 'uppercase',
    letterSpacing: '0.04em',
    color: '#a5b4fc',
    marginBottom: '0.3rem',
  },
  stepsList: {
    marginLeft: '1.15rem',
    fontSize: '0.8rem',
    color: '#cbd5e1',
    lineHeight: 1.5,
  },
  exampleRow: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    gap: '0.5rem',
    flexWrap: 'wrap',
    padding: '0.35rem 0.55rem',
    borderRadius: '6px',
    background: 'rgba(255, 255, 255, 0.03)',
  },
  exampleLink: {
    fontSize: '0.8rem',
    color: '#818cf8',
    textDecoration: 'none',
    fontWeight: '600',
  },
  exampleMeta: {
    fontSize: '0.72rem',
    color: '#94a3b8',
  },
  suggestionBox: {
    display: 'flex',
    alignItems: 'flex-start',
    gap: '0.45rem',
    fontSize: '0.8rem',
    color: '#fef3c7',
    background: 'rgba(245, 158, 11, 0.1)',
    border: '1px solid rgba(245, 158, 11, 0.24)',
    padding: '0.6rem 0.75rem',
    borderRadius: '8px',
    lineHeight: 1.4,
  },
  insuffPanel: {
    padding: '0.8rem 1rem',
    borderRadius: '8px',
    background: 'rgba(15, 23, 42, 0.55)',
    border: '1px dashed rgba(255, 255, 255, 0.12)',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.55rem',
  },
  insuffChip: {
    fontSize: '0.74rem',
    color: '#94a3b8',
    padding: '0.2rem 0.55rem',
    borderRadius: '9999px',
    background: 'rgba(255, 255, 255, 0.04)',
    border: '1px solid rgba(255, 255, 255, 0.08)',
  },
  textBtn: {
    background: 'none',
    border: 'none',
    color: '#818cf8',
    fontSize: '0.78rem',
    fontWeight: '600',
    cursor: 'pointer',
  },
};

export default AlgorithmApproachesSection;
