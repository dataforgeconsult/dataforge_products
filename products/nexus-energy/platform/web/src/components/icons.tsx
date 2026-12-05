// Line icons for Nexus Energy. 18px, currentColor.
import React from "react";

const P = (d: React.ReactNode) => (p: { size?: number }) => (
  <svg width={p.size || 18} height={p.size || 18} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    {d}
  </svg>
);

export const Icon = {
  overview: P(<><path d="M3 12h4l3-7 4 14 3-7h4" /></>),
  structure: P(<><rect x="9" y="3" width="6" height="5" rx="1" /><rect x="3" y="16" width="6" height="5" rx="1" /><rect x="15" y="16" width="6" height="5" rx="1" /><path d="M12 8v4M6 16v-4h12v4" /></>),
  optimus: P(<><circle cx="12" cy="12" r="3.2" /><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1" /></>),
  reservoir: P(<><path d="M3 7c3-2 6 2 9 0s6-2 9 0" /><path d="M3 12c3-2 6 2 9 0s6-2 9 0" /><path d="M3 17c3-2 6 2 9 0s6-2 9 0" /><path d="M12 3v18" /></>),
  flare: P(<><path d="M12 21v-6" /><path d="M8 21h8" /><path d="M12 13c-2.6 0-4-1.8-4-3.9C8 6.5 10.5 5 12 2.5c1.5 2.5 4 4 4 6.6 0 2.1-1.4 3.9-4 3.9z" /></>),
  sentinel: P(<><path d="M2 12h5M17 12h5" /><rect x="7" y="9" width="10" height="6" rx="1" /><path d="M10 9V6M14 9V6M9 6h6" /></>),
  fuel: P(<><path d="M2 16V9h10v7" /><path d="M12 11h4l3 3v2h-7" /><circle cx="6" cy="17.5" r="1.8" /><circle cx="16" cy="17.5" r="1.8" /><path d="M5 9V6h4v3" /></>),
  revenue: P(<><rect x="5" y="3" width="14" height="18" rx="1.5" /><path d="M8 7h8v4H8z" /><path d="M9 15h2M13 15h2M9 18h6" /></>),
  field: P(<><rect x="7" y="2.5" width="10" height="19" rx="2" /><path d="M10 18h4" /><path d="M12 6.5a2.5 2.5 0 0 1 2.5 2.5c0 2-2.5 4.5-2.5 4.5S9.5 11 9.5 9A2.5 2.5 0 0 1 12 6.5z" /></>),
  master: P(<><rect x="3" y="4" width="18" height="16" rx="1.5" /><path d="M3 9h18M8 9v11" /></>),
  scan: P(<><path d="M4 7V4h3M17 4h3v3M20 17v3h-3M7 20H4v-3M4 12h16" /></>),
  portal: P(<><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18" /></>),
  settings: P(<><circle cx="12" cy="12" r="3" /><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1" /></>),
  team: P(<><circle cx="9" cy="8" r="3" /><path d="M3 20a6 6 0 0 1 12 0" /><circle cx="17" cy="9" r="2.5" /><path d="M16 14.5a5 5 0 0 1 5 5.5" /></>),
  key: P(<><circle cx="8" cy="15" r="4" /><path d="M11 12l9-9M17 6l3 3M15 8l2 2" /></>),
  billing: P(<><rect x="3" y="5" width="18" height="14" rx="1.5" /><path d="M3 10h18M7 15h4" /></>),
  audit: P(<><path d="M9 5H5v16h14V5h-4" /><rect x="9" y="3" width="6" height="4" rx="1" /><path d="M8 12h8M8 16h5" /></>),
  admin: P(<><path d="M12 2l3 6 6 .9-4.5 4.3 1 6.3L12 16.6 6.5 19.5l1-6.3L3 8.9 9 8z" /></>),
  menu: P(<><path d="M4 6h16M4 12h16M4 18h16" /></>),
  start: P(<><circle cx="12" cy="12" r="9" /><path d="M8 12l3 3 5-6" /></>),
};

export function NexusMark({ size = 30 }: { size?: number }) {
  // one process line through three stations: upstream, midstream, downstream; the flame is the only warm colour
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden>
      <rect x="1" y="1" width="30" height="30" rx="4" fill="var(--primary-ink)" />
      <path d="M5 22h6l5-12 5 12h6" fill="none" stroke="#fff" strokeWidth="2.2" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx="11" cy="22" r="2.4" fill="var(--primary-ink)" stroke="#fff" strokeWidth="1.8" />
      <circle cx="21" cy="22" r="2.4" fill="var(--primary-ink)" stroke="#fff" strokeWidth="1.8" />
      <path d="M16 9.3c-1.6 0-2.4-1.1-2.4-2.3 0-1.5 1.5-2.4 2.4-3.9.9 1.5 2.4 2.4 2.4 3.9 0 1.2-.8 2.3-2.4 2.3z" fill="var(--accent)" />
    </svg>
  );
}
