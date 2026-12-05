// Line icons for Trade Intelligence Hub. 18px, currentColor.
import React from "react";

const P = (d: React.ReactNode) => (p: { size?: number }) => (
  <svg width={p.size || 18} height={p.size || 18} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    {d}
  </svg>
);

export const Icon = {
  overview: P(<><path d="M3 12h4l3-7 4 14 3-7h4" /></>),
  structure: P(<><rect x="9" y="3" width="6" height="5" rx="1" /><rect x="3" y="16" width="6" height="5" rx="1" /><rect x="15" y="16" width="6" height="5" rx="1" /><path d="M12 8v4M6 16v-4h12v4" /></>),
  field: P(<><rect x="7" y="2.5" width="10" height="19" rx="2" /><path d="M10 18h4" /><path d="M12 6.5a2.5 2.5 0 0 1 2.5 2.5c0 2-2.5 4.5-2.5 4.5S9.5 11 9.5 9A2.5 2.5 0 0 1 12 6.5z" /></>),
  retailers: P(<><path d="M3 9l2-5h14l2 5" /><path d="M3 9h18v2a3 3 0 0 1-6 0 3 3 0 0 1-6 0 3 3 0 0 1-6 0z" /><path d="M5 13v8h14v-8M10 21v-5h4v5" /></>),
  counterfeit: P(<><path d="M4 7V4h3M17 4h3v3M20 17v3h-3M7 20H4v-3" /><path d="M8 8v8M11 8v8M14 8v8M17 8v5" /></>),
  cash: P(<><rect x="2.5" y="6" width="19" height="12" rx="1.5" /><circle cx="12" cy="12" r="2.6" /><path d="M6 9.5v5M18 9.5v5" /></>),
  mesh: P(<><circle cx="5" cy="6" r="2" /><circle cx="19" cy="6" r="2" /><circle cx="12" cy="18" r="2" /><circle cx="12" cy="10" r="2.2" /><path d="M6.7 7.1L10.2 9M17.3 7.1L13.8 9M12 12.2V16" /></>),
  promotions: P(<><path d="M3 12V4h8l10 10-8 8z" /><circle cx="7.5" cy="8.5" r="1.4" /><path d="M10 16l6-6" /></>),
  emissions: P(<><path d="M2 17h11V7H2z" /><path d="M13 11h4l4 3v3h-8" /><circle cx="6" cy="18.5" r="1.8" /><circle cx="17" cy="18.5" r="1.8" /><path d="M6 4c1-1 2 1 3 0" /></>),
  stockout: P(<><path d="M3 4h18M3 11h18M3 18h18M4 4v17M20 4v17" /><path d="M7 7.5h3M7 14.5h2M13 14.5h1" /></>),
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

export function TradeMark({ size = 30 }: { size?: number }) {
  // a stall, a shelf and the line between them; the yellow dot is the record in transit
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden>
      <rect x="1" y="1" width="30" height="30" rx="6" fill="var(--ink)" />
      <path d="M7 21V12l3-3 3 3v9" fill="none" stroke="#fff" strokeWidth="2" strokeLinejoin="round" />
      <path d="M19 10h7M19 15.5h7M19 21h7" stroke="#fff" strokeWidth="2" strokeLinecap="round" />
      <path d="M13 17c2 0 3-1.5 5-1.5" fill="none" stroke="#8f9ae0" strokeWidth="1.6" strokeDasharray="1.6 1.6" />
      <circle cx="16.2" cy="16" r="2.1" fill="var(--accent)" />
    </svg>
  );
}
