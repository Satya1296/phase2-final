import React, { useState, useEffect, useCallback } from 'react';
import {
  CalendarCheck,
  CheckCircle2,
  Clock,
  ExternalLink,
  Flame,
  Lock,
  RefreshCw,
  Sparkles,
  Target,
  TrendingUp,
  AlertCircle,
  Award,
  ArrowRight,
  Info,
} from 'lucide-react';
import StatCard from '../components/StatCard';
import { practicePlanApi, platformApi } from '../services/api';

const formatTagLabel = (tag) => {
  if (!tag) return '';
  const special = {
    dp: 'Dynamic Programming',
    dsu: 'DSU',
    'dfs and similar': 'DFS and Similar',
    fft: 'FFT',
    '2-sat': '2-SAT',
  };
  const lower = String(tag).toLowerCase();
  return special[lower] || lower.replace(/\b\w/g, (c) => c.toUpperCase());
};

const formatDateShort = (isoDate) => {
  if (!isoDate) return '';
  try {
    const dt = new Date(`${isoDate}T00:00:00Z`);
    return dt.toLocaleDateString(undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' });
  } catch {
    return isoDate;
  }
};

const PracticePlanPage = ({ onNavigate }) => {
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  const [eligibility, setEligibility] = useState(null);
  const [plan, setPlan] = useState(null);
  const [problemsPerDay, setProblemsPerDay] = useState(3);
  const [selectedDay, setSelectedDay] = useState(1);

  const loadPlan = useCallback(async (preserveDay = false) => {
    setLoading(true);
    setError('');
    try {
      const data = await practicePlanApi.getPlan();
      setEligibility(data.eligibility || null);
      setPlan(data.plan || null);
      if (data.plan && !preserveDay) {
        setSelectedDay(data.plan.current_day || 1);
      }
      if (data.plan?.problems_per_day) {
        setProblemsPerDay(data.plan.problems_per_day);
      }
    } catch (err) {
      const detail = err.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : err.message || 'Failed to load practice plan.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadPlan(false);
  }, [loadPlan]);

  const handleGenerate = async () => {
    setGenerating(true);
    setError('');
    setMessage('');
    try {
      const newPlan = await practicePlanApi.generatePlan(problemsPerDay);
      setPlan(newPlan);
      setSelectedDay(newPlan.current_day || 1);
      setMessage(
        `Generated your 14-day personalized practice plan with ${newPlan.total_problems} real unsolved problems (${newPlan.weak_topic_match_pct}% matching your weak topics)!`
      );
      // Refresh eligibility snapshot silently
      const elig = await practicePlanApi.getEligibility();
      setEligibility(elig);
    } catch (err) {
      const detail = err.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : err.message || 'Failed to generate practice plan.');
    } finally {
      setGenerating(false);
    }
  };

  const handleSyncAndRefresh = async () => {
    setSyncing(true);
    setError('');
    setMessage('');
    try {
      if (eligibility?.codeforces_connected) {
        const syncRes = await platformApi.syncCodeforces();
        setMessage(syncRes.message || 'Synced Codeforces submissions and updated progress.');
      } else {
        const refreshRes = await practicePlanApi.refreshProgress();
        setMessage(refreshRes.message || 'Checked synced submissions for completed problems.');
      }
      await loadPlan(true);
    } catch (err) {
      const detail = err.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : err.message || 'Failed to refresh progress.');
    } finally {
      setSyncing(false);
    }
  };

  const activeDayObj = plan?.days?.find((d) => d.day_number === selectedDay) || plan?.days?.[0] || null;
  const totalSynced = eligibility?.total_synced_submissions ?? 0;
  const minRequired = eligibility?.minimum_required ?? 50;
  const eligPercent = Math.min(100, Math.round((totalSynced / minRequired) * 100));

  if (loading) {
    return (
      <div style={styles.container}>
        <div className="glass-panel" style={styles.centerBox}>
          <RefreshCw size={28} color="#818cf8" className="spin" />
          <p style={{ color: '#cbd5e1', marginTop: '0.85rem', fontSize: '0.95rem' }}>
            Loading your personalized 14-day practice plan...
          </p>
        </div>
      </div>
    );
  }

  return (
    <div style={styles.container}>
      {/* Inline responsive helper rules scoped to this page */}
      <style>{`
        .pp-days-grid {
          display: grid;
          grid-template-columns: repeat(7, minmax(0, 1fr));
          gap: 0.65rem;
        }
        .pp-stats-grid {
          display: grid;
          grid-template-columns: repeat(4, minmax(0, 1fr));
          gap: 1rem;
        }
        .pp-topics-grid {
          display: grid;
          grid-template-columns: repeat(3, minmax(0, 1fr));
          gap: 0.85rem;
        }
        @media (max-width: 1100px) {
          .pp-days-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }
          .pp-stats-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
          .pp-topics-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
        }
        @media (max-width: 640px) {
          .pp-days-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
          .pp-stats-grid { grid-template-columns: 1fr; }
          .pp-topics-grid { grid-template-columns: 1fr; }
        }
      `}</style>

      {/* Page Header Banner */}
      <div className="glass-panel" style={styles.headerBanner}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.9rem' }}>
          <div style={styles.iconBox}>
            <CalendarCheck size={24} color="#34d399" />
          </div>
          <div>
            <h1 style={styles.title}>My Practice Plan</h1>
            <p style={styles.subtitle}>
              14-day adaptive roadmap built from real unsolved Codeforces problems tailored to your weakest topics.
            </p>
          </div>
        </div>

        {eligibility?.eligible && (
          <div style={styles.headerControls}>
            <select
              value={problemsPerDay}
              onChange={(e) => setProblemsPerDay(Number(e.target.value))}
              className="input-field"
              style={styles.perDaySelect}
              aria-label="Problems per day"
              disabled={generating}
            >
              <option value={3}>3 problems / day (42 total)</option>
              <option value={4}>4 problems / day (56 total)</option>
              <option value={5}>5 problems / day (70 total)</option>
            </select>

            {plan && (
              <button
                onClick={handleSyncAndRefresh}
                disabled={syncing || generating}
                className="btn-secondary"
              >
                <RefreshCw size={15} className={syncing ? 'spin' : ''} />
                <span>{syncing ? 'Checking...' : eligibility?.codeforces_connected ? 'Sync & Check Progress' : 'Check Progress'}</span>
              </button>
            )}

            <button
              onClick={handleGenerate}
              disabled={generating || syncing}
              className="btn-primary"
            >
              {generating ? <RefreshCw size={15} className="spin" /> : <Sparkles size={15} />}
              <span>{generating ? 'Generating...' : plan ? 'Regenerate Plan' : 'Generate 14-Day Plan'}</span>
            </button>
          </div>
        )}
      </div>

      {/* Feedback Alerts */}
      {message && (
        <div style={styles.successAlert}>
          <CheckCircle2 size={16} />
          <span>{message}</span>
        </div>
      )}
      {error && (
        <div style={styles.errorAlert}>
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {/* Eligibility Gate (< 50 synced submissions) */}
      {!eligibility?.eligible && (
        <div className="glass-panel" style={styles.lockedCard}>
          <div style={styles.lockIconCircle}>
            <Lock size={30} color="#fbbf24" />
          </div>
          <h2 style={{ fontSize: '1.35rem', fontWeight: '700', color: '#f9fafb' }}>
            Sync More Submissions to Unlock Your Practice Plan
          </h2>
          <p style={{ color: '#9ca3af', maxWidth: '580px', fontSize: '0.92rem' }}>
            {eligibility?.message ||
              `You need at least ${minRequired} synced submissions to identify your weak topics accurately and build a personalized 14-day plan.`}
          </p>

          <div style={styles.eligProgressWrap}>
            <div style={styles.eligProgressMeta}>
              <span style={{ color: '#e5e7eb', fontWeight: '600' }}>
                Synced Submissions: {totalSynced} / {minRequired}
              </span>
              <span style={{ color: '#fbbf24', fontWeight: '700' }}>{eligPercent}%</span>
            </div>
            <div style={styles.progressTrack}>
              <div
                style={{
                  ...styles.progressFill,
                  width: `${eligPercent}%`,
                  background: 'linear-gradient(90deg, #f59e0b, #fbbf24)',
                }}
              />
            </div>
          </div>

          {onNavigate && (
            <button onClick={() => onNavigate('dashboard')} className="btn-primary" style={{ marginTop: '0.5rem' }}>
              <span>Go to Dashboard to Sync Submissions</span>
              <ArrowRight size={16} />
            </button>
          )}
        </div>
      )}

      {/* Eligible Empty State (no plan generated yet) */}
      {eligibility?.eligible && !plan && (
        <div className="glass-panel" style={styles.emptyCard}>
          <div style={styles.emptyIconCircle}>
            <Target size={32} color="#818cf8" />
          </div>
          <h2 style={{ fontSize: '1.35rem', fontWeight: '700', color: '#f9fafb' }}>
            Ready to Generate Your 14-Day Practice Plan!
          </h2>
          <p style={{ color: '#9ca3af', maxWidth: '600px', fontSize: '0.92rem' }}>
            We found <strong style={{ color: '#34d399' }}>{totalSynced}</strong> synced submissions. Click{' '}
            <strong>Generate 14-Day Plan</strong> above to fetch real, unsolved Codeforces problems targeting your
            three weakest topics.
          </p>

          {eligibility.weak_topics_preview?.length > 0 && (
            <div style={styles.previewWeakWrap}>
              <span style={{ fontSize: '0.78rem', color: '#9ca3af', fontWeight: '600' }}>
                Detected Weak Topics Preview:
              </span>
              <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', justifyContent: 'center' }}>
                {eligibility.weak_topics_preview.map((t) => (
                  <span key={t.tag} style={styles.weakPill}>
                    {formatTagLabel(t.tag)} · {t.accuracy_percent}% acc
                  </span>
                ))}
              </div>
            </div>
          )}

          <button onClick={handleGenerate} disabled={generating} className="btn-primary" style={{ marginTop: '0.5rem' }}>
            {generating ? <RefreshCw size={16} className="spin" /> : <Sparkles size={16} />}
            <span>{generating ? 'Building Your Plan...' : `Generate 14-Day Plan (${problemsPerDay}/day)`}</span>
          </button>
        </div>
      )}

      {/* Active Practice Plan Dashboard */}
      {plan && (
        <>
          {/* KPI Summary Cards */}
          <div className="pp-stats-grid">
            <StatCard
              title="Total Plan Progress"
              value={`${plan.completion_percentage}%`}
              subtitle={`${plan.completed_days} / ${plan.duration_days} full days completed`}
              icon={TrendingUp}
              color="#6366f1"
            />
            <StatCard
              title="Completed Problems"
              value={plan.completed_problems}
              subtitle={`Out of ${plan.total_problems} total problems`}
              icon={CheckCircle2}
              color="#10b981"
            />
            <StatCard
              title="Remaining Problems"
              value={plan.remaining_problems}
              subtitle={`Day ${plan.current_day} of ${plan.duration_days} active`}
              icon={Clock}
              color="#f59e0b"
            />
            <StatCard
              title="Current Practice Streak"
              value={`${plan.current_streak}d`}
              subtitle={`Longest streak: ${plan.longest_streak} day${plan.longest_streak !== 1 ? 's' : ''}`}
              icon={Flame}
              color="#ec4899"
            />
          </div>

          {/* Overall Progress Bar + Target Difficulty Info */}
          <div className="glass-panel" style={styles.panel}>
            <div style={styles.overallTopRow}>
              <div>
                <h2 style={styles.sectionTitle}>Weak Topics & Target Difficulty</h2>
                <p style={{ fontSize: '0.82rem', color: '#9ca3af', marginTop: '0.15rem' }}>
                  {plan.weak_topic_match_pct}% of planned problems target your 3 weakest topics · Rating band:{' '}
                  <strong style={{ color: '#a5b4fc' }}>
                    {plan.min_rating}–{plan.max_rating}
                  </strong>
                  {plan.user_rating ? ` (Current Rating: ${plan.user_rating})` : ''}
                </p>
              </div>
              <div style={styles.overallPctBadge}>{plan.completion_percentage}% Done</div>
            </div>

            <div style={styles.progressTrack}>
              <div
                style={{
                  ...styles.progressFill,
                  width: `${Math.min(100, plan.completion_percentage)}%`,
                  background: 'linear-gradient(90deg, #6366f1, #10b981)',
                }}
              />
            </div>

            {plan.difficulty_fallback && plan.difficulty_note && (
              <div style={styles.fallbackNotice}>
                <Info size={15} style={{ flexShrink: 0, marginTop: '1px' }} />
                <span>{plan.difficulty_note}</span>
              </div>
            )}

            {plan.weak_topics?.length > 0 && (
              <div className="pp-topics-grid" style={{ marginTop: '0.85rem' }}>
                {plan.weak_topics.map((topic, idx) => (
                  <div key={topic.tag} style={styles.topicCard}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <span style={styles.topicRank}>#{idx + 1} Weak Topic</span>
                      <span style={styles.topicMastery}>Mastery {topic.mastery_score}%</span>
                    </div>
                    <div style={styles.topicName}>{formatTagLabel(topic.tag)}</div>
                    <div style={styles.topicMeta}>
                      {topic.accuracy_percent}% accuracy · {topic.failed_attempts} failed · {topic.unresolved_problems} unresolved
                    </div>
                    <div style={{ ...styles.progressTrack, height: '5px', marginTop: '0.4rem' }}>
                      <div
                        style={{
                          ...styles.progressFill,
                          width: `${Math.max(4, Math.min(100, topic.mastery_score))}%`,
                          background: idx === 0 ? '#ef4444' : idx === 1 ? '#f59e0b' : '#eab308',
                        }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 14-Day Calendar Strip */}
          <div className="glass-panel" style={styles.panel}>
            <div style={styles.calendarHeader}>
              <h2 style={styles.sectionTitle}>14-Day Practice Calendar</h2>
              <span style={{ fontSize: '0.8rem', color: '#9ca3af' }}>
                Select a day to view its scheduled problems
              </span>
            </div>

            <div className="pp-days-grid">
              {plan.days.map((day) => {
                const isSelected = day.day_number === selectedDay;
                const statusColor = day.is_completed
                  ? '#10b981'
                  : day.completed_problems > 0
                  ? '#f59e0b'
                  : '#64748b';
                return (
                  <button
                    key={day.day_number}
                    onClick={() => setSelectedDay(day.day_number)}
                    style={{
                      ...styles.dayTile,
                      ...(isSelected ? styles.dayTileSelected : {}),
                      ...(day.is_completed ? styles.dayTileCompleted : {}),
                    }}
                  >
                    <div style={styles.dayTileTop}>
                      <span style={{ fontWeight: '700', fontSize: '0.86rem', color: '#f3f4f6' }}>
                        Day {day.day_number}
                      </span>
                      {day.is_today && <span style={styles.todayChip}>TODAY</span>}
                      {day.is_completed && !day.is_today && (
                        <CheckCircle2 size={14} color="#34d399" />
                      )}
                    </div>
                    <div style={{ fontSize: '0.72rem', color: '#9ca3af' }}>
                      {formatDateShort(day.date)}
                    </div>
                    <div style={{ ...styles.dayTileCount, color: statusColor }}>
                      {day.completed_problems} / {day.total_problems} done
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Selected Day's Problem Cards */}
          {activeDayObj && (
            <div className="glass-panel" style={styles.panel}>
              <div style={styles.dayHeaderRow}>
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.6rem', flexWrap: 'wrap' }}>
                    <h2 style={styles.sectionTitle}>
                      Day {activeDayObj.day_number} Problems
                    </h2>
                    {activeDayObj.is_today && <span style={styles.todayChip}>TODAY</span>}
                    {activeDayObj.is_completed && (
                      <span className="badge badge-accepted">
                        <Award size={12} style={{ marginRight: '0.25rem' }} />
                        Day Completed
                      </span>
                    )}
                  </div>
                  <p style={{ fontSize: '0.82rem', color: '#9ca3af', marginTop: '0.2rem' }}>
                    {formatDateShort(activeDayObj.date)} · {activeDayObj.completed_problems} completed,{' '}
                    {activeDayObj.remaining_problems} pending
                  </p>
                </div>

                <div style={{ display: 'flex', gap: '0.5rem' }}>
                  <button
                    className="btn-secondary"
                    style={{ padding: '0.45rem 0.8rem', fontSize: '0.82rem' }}
                    disabled={selectedDay <= 1}
                    onClick={() => setSelectedDay((d) => Math.max(1, d - 1))}
                  >
                    Prev Day
                  </button>
                  <button
                    className="btn-secondary"
                    style={{ padding: '0.45rem 0.8rem', fontSize: '0.82rem' }}
                    disabled={selectedDay >= plan.duration_days}
                    onClick={() => setSelectedDay((d) => Math.min(plan.duration_days, d + 1))}
                  >
                    Next Day
                  </button>
                </div>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.85rem' }}>
                {activeDayObj.problems.map((prob) => {
                  const isDone = prob.status === 'completed';
                  return (
                    <div
                      key={prob.id}
                      style={{
                        ...styles.problemCard,
                        ...(isDone ? styles.problemCardCompleted : {}),
                      }}
                    >
                      <div style={styles.problemTopRow}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.6rem', flexWrap: 'wrap' }}>
                          {isDone ? (
                            <CheckCircle2 size={20} color="#34d399" />
                          ) : (
                            <Clock size={20} color="#fbbf24" />
                          )}
                          <a
                            href={prob.problem_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            style={styles.problemLinkTitle}
                          >
                            {prob.problem_name}
                            <ExternalLink size={14} style={{ marginLeft: '0.35rem', verticalAlign: 'middle' }} />
                          </a>
                          <span style={styles.problemIdBadge}>{prob.problem_id}</span>
                        </div>

                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem', flexWrap: 'wrap' }}>
                          <span className="badge badge-platform">{prob.platform}</span>
                          {prob.rating && (
                            <span style={styles.ratingBadge}>Rating {prob.rating}</span>
                          )}
                          <span className={`badge ${isDone ? 'badge-accepted' : 'badge-tle'}`}>
                            {isDone ? 'Completed' : 'Pending'}
                          </span>
                        </div>
                      </div>

                      <p style={styles.reasonText}>
                        <Sparkles size={13} color="#a5b4fc" style={{ flexShrink: 0, marginTop: '3px' }} />
                        <span>{prob.reason}</span>
                      </p>

                      <div style={styles.problemFooter}>
                        <div style={{ display: 'flex', gap: '0.4rem', flexWrap: 'wrap', alignItems: 'center' }}>
                          <span style={styles.dayPill}>Day {prob.day_number}</span>
                          {prob.is_weak_topic_match && (
                            <span style={styles.weakMatchPill}>Weak Topic Focus</span>
                          )}
                          {(prob.tags || []).map((tag) => (
                            <span key={tag} style={styles.tagChip}>
                              {formatTagLabel(tag)}
                            </span>
                          ))}
                        </div>

                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
                          {isDone && prob.completed_at && (
                            <span style={{ fontSize: '0.75rem', color: '#34d399' }}>
                              Completed {new Date(prob.completed_at).toLocaleDateString()}
                            </span>
                          )}
                          <a
                            href={prob.problem_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            style={styles.solveBtn}
                          >
                            <span>{isDone ? 'View Problem' : 'Solve on Codeforces'}</span>
                            <ExternalLink size={13} />
                          </a>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
};

const styles = {
  container: {
    padding: '1.75rem',
    display: 'flex',
    flexDirection: 'column',
    gap: '1.25rem',
    maxWidth: '1400px',
    margin: '0 auto',
  },
  centerBox: {
    padding: '3.5rem 2rem',
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    justifyContent: 'center',
  },
  headerBanner: {
    padding: '1.4rem 1.75rem',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '1rem',
    flexWrap: 'wrap',
  },
  iconBox: {
    width: '44px',
    height: '44px',
    borderRadius: '10px',
    background: 'rgba(16, 185, 129, 0.14)',
    border: '1px solid rgba(16, 185, 129, 0.3)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
  },
  title: {
    fontSize: '1.5rem',
    fontWeight: '800',
    color: '#f9fafb',
  },
  subtitle: {
    fontSize: '0.86rem',
    color: '#9ca3af',
    marginTop: '0.15rem',
  },
  headerControls: {
    display: 'flex',
    alignItems: 'center',
    gap: '0.65rem',
    flexWrap: 'wrap',
  },
  perDaySelect: {
    width: 'auto',
    padding: '0.55rem 0.8rem',
    fontSize: '0.84rem',
  },
  successAlert: {
    background: 'rgba(16, 185, 129, 0.14)',
    border: '1px solid rgba(16, 185, 129, 0.3)',
    color: '#34d399',
    padding: '0.7rem 1rem',
    borderRadius: '8px',
    fontSize: '0.86rem',
    display: 'flex',
    alignItems: 'center',
    gap: '0.5rem',
  },
  errorAlert: {
    background: 'rgba(239, 68, 68, 0.14)',
    border: '1px solid rgba(239, 68, 68, 0.3)',
    color: '#f87171',
    padding: '0.7rem 1rem',
    borderRadius: '8px',
    fontSize: '0.86rem',
    display: 'flex',
    alignItems: 'center',
    gap: '0.5rem',
  },
  lockedCard: {
    padding: '3rem 2rem',
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    textAlign: 'center',
    gap: '0.9rem',
  },
  lockIconCircle: {
    width: '64px',
    height: '64px',
    borderRadius: '50%',
    background: 'rgba(245, 158, 11, 0.15)',
    border: '1px solid rgba(245, 158, 11, 0.35)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
  },
  eligProgressWrap: {
    width: '100%',
    maxWidth: '460px',
    marginTop: '0.5rem',
  },
  eligProgressMeta: {
    display: 'flex',
    justifyContent: 'space-between',
    fontSize: '0.85rem',
    marginBottom: '0.4rem',
  },
  emptyCard: {
    padding: '3rem 2rem',
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    textAlign: 'center',
    gap: '0.9rem',
  },
  emptyIconCircle: {
    width: '64px',
    height: '64px',
    borderRadius: '50%',
    background: 'rgba(99, 102, 241, 0.15)',
    border: '1px solid rgba(99, 102, 241, 0.35)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
  },
  previewWeakWrap: {
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    gap: '0.5rem',
    marginTop: '0.25rem',
  },
  weakPill: {
    background: 'rgba(239, 68, 68, 0.12)',
    border: '1px solid rgba(239, 68, 68, 0.3)',
    color: '#fca5a5',
    fontSize: '0.78rem',
    fontWeight: '600',
    padding: '0.28rem 0.7rem',
    borderRadius: '9999px',
  },
  panel: {
    padding: '1.35rem 1.5rem',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.9rem',
  },
  sectionTitle: {
    fontSize: '1.12rem',
    fontWeight: '700',
    color: '#f3f4f6',
  },
  overallTopRow: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    gap: '1rem',
    flexWrap: 'wrap',
  },
  overallPctBadge: {
    padding: '0.35rem 0.8rem',
    borderRadius: '9999px',
    background: 'rgba(99, 102, 241, 0.16)',
    border: '1px solid rgba(99, 102, 241, 0.35)',
    color: '#a5b4fc',
    fontSize: '0.84rem',
    fontWeight: '700',
  },
  progressTrack: {
    width: '100%',
    height: '8px',
    borderRadius: '9999px',
    background: 'rgba(255, 255, 255, 0.08)',
    overflow: 'hidden',
  },
  progressFill: {
    height: '100%',
    borderRadius: '9999px',
    transition: 'width 0.35s ease',
  },
  fallbackNotice: {
    display: 'flex',
    alignItems: 'flex-start',
    gap: '0.5rem',
    padding: '0.6rem 0.85rem',
    borderRadius: '8px',
    background: 'rgba(245, 158, 11, 0.1)',
    border: '1px solid rgba(245, 158, 11, 0.25)',
    color: '#fcd34d',
    fontSize: '0.8rem',
  },
  topicCard: {
    padding: '0.85rem 1rem',
    borderRadius: '10px',
    background: 'rgba(15, 23, 42, 0.72)',
    border: '1px solid rgba(255, 255, 255, 0.08)',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.2rem',
  },
  topicRank: {
    fontSize: '0.7rem',
    fontWeight: '700',
    color: '#fca5a5',
    textTransform: 'uppercase',
    letterSpacing: '0.04em',
  },
  topicMastery: {
    fontSize: '0.72rem',
    fontWeight: '600',
    color: '#cbd5e1',
  },
  topicName: {
    fontSize: '0.98rem',
    fontWeight: '700',
    color: '#f9fafb',
    marginTop: '0.15rem',
  },
  topicMeta: {
    fontSize: '0.76rem',
    color: '#9ca3af',
  },
  calendarHeader: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    flexWrap: 'wrap',
    gap: '0.5rem',
  },
  dayTile: {
    padding: '0.75rem 0.85rem',
    borderRadius: '10px',
    background: 'rgba(15, 23, 42, 0.65)',
    border: '1px solid rgba(255, 255, 255, 0.08)',
    cursor: 'pointer',
    textAlign: 'left',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.25rem',
    transition: 'all 0.2s ease',
  },
  dayTileSelected: {
    borderColor: '#6366f1',
    background: 'rgba(99, 102, 241, 0.16)',
    boxShadow: '0 0 0 1px rgba(99, 102, 241, 0.45)',
  },
  dayTileCompleted: {
    borderColor: 'rgba(16, 185, 129, 0.45)',
    background: 'rgba(16, 185, 129, 0.1)',
  },
  dayTileTop: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '0.25rem',
  },
  dayTileCount: {
    fontSize: '0.75rem',
    fontWeight: '700',
    marginTop: '0.15rem',
  },
  todayChip: {
    fontSize: '0.62rem',
    fontWeight: '800',
    letterSpacing: '0.05em',
    padding: '0.12rem 0.4rem',
    borderRadius: '4px',
    background: 'rgba(99, 102, 241, 0.25)',
    color: '#c7d2fe',
    border: '1px solid rgba(99, 102, 241, 0.45)',
  },
  dayHeaderRow: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    flexWrap: 'wrap',
    gap: '0.75rem',
  },
  problemCard: {
    padding: '1.1rem 1.25rem',
    borderRadius: '10px',
    background: 'rgba(15, 23, 42, 0.72)',
    border: '1px solid rgba(255, 255, 255, 0.08)',
    display: 'flex',
    flexDirection: 'column',
    gap: '0.65rem',
  },
  problemCardCompleted: {
    borderColor: 'rgba(16, 185, 129, 0.35)',
    background: 'rgba(16, 185, 129, 0.06)',
  },
  problemTopRow: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    flexWrap: 'wrap',
    gap: '0.65rem',
  },
  problemLinkTitle: {
    color: '#f9fafb',
    textDecoration: 'none',
    fontSize: '1.02rem',
    fontWeight: '700',
  },
  problemIdBadge: {
    fontFamily: 'var(--font-code)',
    fontSize: '0.74rem',
    padding: '0.15rem 0.45rem',
    borderRadius: '4px',
    background: 'rgba(255, 255, 255, 0.07)',
    color: '#cbd5e1',
  },
  ratingBadge: {
    fontSize: '0.74rem',
    fontWeight: '700',
    padding: '0.22rem 0.55rem',
    borderRadius: '9999px',
    background: 'rgba(6, 182, 212, 0.14)',
    color: '#67e8f9',
    border: '1px solid rgba(6, 182, 212, 0.3)',
  },
  reasonText: {
    display: 'flex',
    alignItems: 'flex-start',
    gap: '0.45rem',
    fontSize: '0.86rem',
    color: '#cbd5e1',
    lineHeight: 1.45,
  },
  problemFooter: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    flexWrap: 'wrap',
    gap: '0.6rem',
    paddingTop: '0.45rem',
    borderTop: '1px solid rgba(255, 255, 255, 0.06)',
  },
  dayPill: {
    fontSize: '0.72rem',
    fontWeight: '600',
    padding: '0.18rem 0.5rem',
    borderRadius: '5px',
    background: 'rgba(255, 255, 255, 0.06)',
    color: '#cbd5e1',
  },
  weakMatchPill: {
    fontSize: '0.7rem',
    fontWeight: '700',
    padding: '0.18rem 0.5rem',
    borderRadius: '5px',
    background: 'rgba(236, 72, 153, 0.14)',
    color: '#f9a8d4',
    border: '1px solid rgba(236, 72, 153, 0.3)',
  },
  tagChip: {
    fontSize: '0.72rem',
    padding: '0.18rem 0.5rem',
    borderRadius: '5px',
    background: 'rgba(99, 102, 241, 0.1)',
    color: '#a5b4fc',
    border: '1px solid rgba(99, 102, 241, 0.2)',
  },
  solveBtn: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '0.35rem',
    fontSize: '0.8rem',
    fontWeight: '600',
    color: '#818cf8',
    textDecoration: 'none',
    padding: '0.35rem 0.7rem',
    borderRadius: '6px',
    background: 'rgba(99, 102, 241, 0.12)',
    border: '1px solid rgba(99, 102, 241, 0.25)',
  },
};

export default PracticePlanPage;
