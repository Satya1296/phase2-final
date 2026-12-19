import React from 'react';

const DEFAULT_PALETTE = [
  '#10b981',
  '#ef4444',
  '#f59e0b',
  '#8b5cf6',
  '#06b6d4',
  '#3b82f6',
  '#64748b',
];

export const VerticalBarChart = ({ data = [], color = '#6366f1', height = 220, emptyText = 'No data available' }) => {
  if (!data.length || data.every((d) => (d.value || 0) === 0)) {
    return <div style={{ ...styles.empty, height }}>{emptyText}</div>;
  }

  const maxVal = Math.max(...data.map((d) => d.value || 0), 1);
  const svgW = 540;
  const svgH = height;
  const padL = 42;
  const padR = 16;
  const padT = 22;
  const padB = 46;
  const plotW = svgW - padL - padR;
  const plotH = svgH - padT - padB;
  const step = plotW / data.length;
  const barW = Math.min(54, Math.max(18, step * 0.58));

  const ticks = [0, Math.round(maxVal / 2), maxVal];

  return (
    <div style={styles.wrap}>
      <svg viewBox={`0 0 ${svgW} ${svgH}`} style={{ width: '100%', height: 'auto', display: 'block' }}>
        {ticks.map((tick, idx) => {
          const y = padT + plotH - (tick / maxVal) * plotH;
          return (
            <g key={idx}>
              <line x1={padL} y1={y} x2={svgW - padR} y2={y} stroke="rgba(255,255,255,0.08)" strokeDasharray="3,3" />
              <text x={padL - 8} y={y + 4} textAnchor="end" fill="#94a3b8" fontSize="11">
                {tick}
              </text>
            </g>
          );
        })}

        {data.map((item, idx) => {
          const val = item.value || 0;
          const barH = (val / maxVal) * plotH;
          const x = padL + idx * step + (step - barW) / 2;
          const y = padT + plotH - barH;
          const barColor = item.color || color;
          return (
            <g key={item.label}>
              <rect
                x={x}
                y={y}
                width={barW}
                height={Math.max(val > 0 ? 3 : 0, barH)}
                rx="5"
                fill={barColor}
                opacity="0.92"
              >
                <title>{`${item.label}: ${val}`}</title>
              </rect>
              <text x={x + barW / 2} y={y - 6} textAnchor="middle" fill="#e2e8f0" fontSize="11" fontWeight="700">
                {val}
              </text>
              <text
                x={x + barW / 2}
                y={svgH - padB + 18}
                textAnchor="middle"
                fill="#9ca3af"
                fontSize="11"
              >
                {item.shortLabel || item.label}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
};

export const HorizontalBarChart = ({ data = [], color = '#06b6d4', emptyText = 'No topic metadata available' }) => {
  if (!data.length) {
    return <div style={{ ...styles.empty, height: 140 }}>{emptyText}</div>;
  }

  const maxVal = Math.max(...data.map((d) => d.value || 0), 1);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.6rem' }}>
      {data.map((item) => {
        const val = item.value || 0;
        const pct = Math.max(val > 0 ? 3 : 0, Math.round((val / maxVal) * 100));
        return (
          <div key={item.label} style={styles.hbarRow} title={`${item.label}: ${val} solved`}>
            <div style={styles.hbarLabel}>{item.label}</div>
            <div style={styles.hbarTrack}>
              <div
                style={{
                  ...styles.hbarFill,
                  width: `${pct}%`,
                  background: item.color || color,
                }}
              />
            </div>
            <div style={styles.hbarValue}>{val}</div>
          </div>
        );
      })}
    </div>
  );
};

export const DonutChart = ({ data = [], size = 180, emptyText = 'No verdict data' }) => {
  const total = data.reduce((acc, d) => acc + (d.value || 0), 0);
  if (!data.length || total === 0) {
    return <div style={{ ...styles.empty, height: size }}>{emptyText}</div>;
  }

  const radius = 64;
  const stroke = 24;
  const cx = size / 2;
  const cy = size / 2;
  const circumference = 2 * Math.PI * radius;

  const slices = data.reduce((acc, item, idx) => {
    const startOffset = acc.length > 0 ? acc[acc.length - 1].endOffset : 0;
    const frac = (item.value || 0) / total;
    const dash = frac * circumference;
    acc.push({
      ...item,
      dash,
      offset: startOffset,
      endOffset: startOffset + dash,
      color: item.color || DEFAULT_PALETTE[idx % DEFAULT_PALETTE.length],
      pct: Math.round(frac * 1000) / 10,
    });
    return acc;
  }, []);

  return (
    <div style={styles.donutWrap}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} style={{ flexShrink: 0 }}>
        <circle cx={cx} cy={cy} r={radius} fill="none" stroke="rgba(255,255,255,0.06)" strokeWidth={stroke} />
        {slices.map((s) => (
          <circle
            key={s.label}
            cx={cx}
            cy={cy}
            r={radius}
            fill="none"
            stroke={s.color}
            strokeWidth={stroke}
            strokeDasharray={`${s.dash} ${circumference}`}
            strokeDashoffset={-s.offset}
            transform={`rotate(-90 ${cx} ${cy})`}
          >
            <title>{`${s.label}: ${s.value} (${s.pct}%)`}</title>
          </circle>
        ))}
        <text x={cx} y={cy - 4} textAnchor="middle" fill="#f9fafb" fontSize="20" fontWeight="800">
          {total}
        </text>
        <text x={cx} y={cy + 14} textAnchor="middle" fill="#9ca3af" fontSize="10.5">
          Total Subs
        </text>
      </svg>

      <div style={styles.legend}>
        {slices.map((s) => (
          <div key={s.label} style={styles.legendRow}>
            <span style={{ ...styles.legendDot, backgroundColor: s.color }} />
            <span style={{ color: '#e2e8f0', fontSize: '0.82rem', flex: 1 }}>{s.label}</span>
            <span style={{ color: '#9ca3af', fontSize: '0.8rem', fontWeight: '600' }}>
              {s.value} ({s.pct}%)
            </span>
          </div>
        ))}
      </div>
    </div>
  );
};

export const TrendLineChart = ({ data = [], height = 220, emptyText = 'No activity data available' }) => {
  if (!data.length) {
    return <div style={{ ...styles.empty, height }}>{emptyText}</div>;
  }

  const maxVal = Math.max(...data.map((d) => d.total || 0), 1);
  const svgW = 640;
  const svgH = height;
  const padL = 42;
  const padR = 18;
  const padT = 20;
  const padB = 42;
  const plotW = svgW - padL - padR;
  const plotH = svgH - padT - padB;

  const getX = (idx) => {
    if (data.length === 1) return padL + plotW / 2;
    return padL + (idx / (data.length - 1)) * plotW;
  };
  const getY = (val) => padT + plotH - (val / maxVal) * plotH;

  const totalLine = data.map((d, i) => `${getX(i)},${getY(d.total || 0)}`).join(' ');
  const accLine = data.map((d, i) => `${getX(i)},${getY(d.accepted || 0)}`).join(' ');
  const ticks = [0, Math.round(maxVal / 2), maxVal];
  const labelStride = Math.max(1, Math.ceil(data.length / 8));

  return (
    <div style={styles.wrap}>
      <div style={styles.lineLegend}>
        <span style={styles.lineLegendItem}>
          <span style={{ ...styles.lineSwatch, background: '#818cf8' }} /> Total Submissions
        </span>
        <span style={styles.lineLegendItem}>
          <span style={{ ...styles.lineSwatch, background: '#34d399' }} /> Accepted Submissions
        </span>
      </div>
      <svg viewBox={`0 0 ${svgW} ${svgH}`} style={{ width: '100%', height: 'auto', display: 'block' }}>
        {ticks.map((tick, idx) => {
          const y = getY(tick);
          return (
            <g key={idx}>
              <line x1={padL} y1={y} x2={svgW - padR} y2={y} stroke="rgba(255,255,255,0.08)" strokeDasharray="3,3" />
              <text x={padL - 8} y={y + 4} textAnchor="end" fill="#94a3b8" fontSize="11">
                {tick}
              </text>
            </g>
          );
        })}

        {data.length > 1 && (
          <>
            <polyline fill="none" stroke="#818cf8" strokeWidth="2.5" strokeLinejoin="round" points={totalLine} />
            <polyline fill="none" stroke="#34d399" strokeWidth="2.5" strokeLinejoin="round" points={accLine} />
          </>
        )}

        {data.map((d, i) => (
          <g key={d.label}>
            <circle cx={getX(i)} cy={getY(d.total || 0)} r="4" fill="#818cf8">
              <title>{`${d.label}: ${d.total} total, ${d.accepted} accepted`}</title>
            </circle>
            <circle cx={getX(i)} cy={getY(d.accepted || 0)} r="3.5" fill="#34d399">
              <title>{`${d.label}: ${d.accepted} accepted`}</title>
            </circle>
            {(i % labelStride === 0 || i === data.length - 1) && (
              <text x={getX(i)} y={svgH - padB + 18} textAnchor="middle" fill="#9ca3af" fontSize="10.5">
                {d.label}
              </text>
            )}
          </g>
        ))}
      </svg>
    </div>
  );
};

const styles = {
  wrap: {
    width: '100%',
    overflow: 'hidden',
  },
  empty: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    color: '#9ca3af',
    fontSize: '0.85rem',
    background: 'rgba(15, 23, 42, 0.45)',
    borderRadius: '8px',
    border: '1px dashed rgba(255, 255, 255, 0.1)',
  },
  hbarRow: {
    display: 'grid',
    gridTemplateColumns: '150px 1fr 44px',
    alignItems: 'center',
    gap: '0.75rem',
  },
  hbarLabel: {
    fontSize: '0.82rem',
    color: '#e2e8f0',
    whiteSpace: 'nowrap',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
  },
  hbarTrack: {
    height: '12px',
    borderRadius: '9999px',
    background: 'rgba(255, 255, 255, 0.07)',
    overflow: 'hidden',
  },
  hbarFill: {
    height: '100%',
    borderRadius: '9999px',
    transition: 'width 0.35s ease',
  },
  hbarValue: {
    fontSize: '0.82rem',
    fontWeight: '700',
    color: '#cbd5e1',
    textAlign: 'right',
    fontFamily: 'var(--font-code)',
  },
  donutWrap: {
    display: 'flex',
    alignItems: 'center',
    gap: '1.5rem',
    flexWrap: 'wrap',
    justifyContent: 'center',
  },
  legend: {
    display: 'flex',
    flexDirection: 'column',
    gap: '0.45rem',
    minWidth: '210px',
    flex: 1,
  },
  legendRow: {
    display: 'flex',
    alignItems: 'center',
    gap: '0.5rem',
  },
  legendDot: {
    width: '10px',
    height: '10px',
    borderRadius: '3px',
    flexShrink: 0,
  },
  lineLegend: {
    display: 'flex',
    gap: '1rem',
    justifyContent: 'flex-end',
    marginBottom: '0.35rem',
    fontSize: '0.78rem',
    color: '#cbd5e1',
  },
  lineLegendItem: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '0.4rem',
  },
  lineSwatch: {
    width: '12px',
    height: '3px',
    borderRadius: '2px',
    display: 'inline-block',
  },
};
