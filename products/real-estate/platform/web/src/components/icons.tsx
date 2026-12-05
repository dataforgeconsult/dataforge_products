// Small line icons drawn for this product (survey / property vocabulary). 18px, currentColor.
import React from "react";

const P = (d: React.ReactNode) => (p: { size?: number }) => (
  <svg width={p.size || 18} height={p.size || 18} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    {d}
  </svg>
);

export const Icon = {
  overview: P(<><path d="M3 11l9-7 9 7" /><path d="M5 10v10h14V10" /><path d="M10 20v-6h4v6" /></>),
  entity: P(<><circle cx="7" cy="8" r="3" /><circle cx="17" cy="8" r="3" /><path d="M7 11v2a5 5 0 0 0 10 0v-2" /><circle cx="12" cy="19" r="2" /></>),
  registry: P(<><path d="M6 3h9l4 4v14H6z" /><path d="M15 3v4h4" /><path d="M9 13l2 2 4-4" /></>),
  rentrisk: P(<><path d="M4 19h16" /><path d="M6 16l4-5 3 3 5-7" /><circle cx="18" cy="7" r="1.5" /></>),
  avm: P(<><path d="M4 21V9l8-6 8 6v12" /><path d="M9 14h6M12 11v6" /></>),
  vacancy: P(<><rect x="4" y="3" width="16" height="18" rx="1" /><path d="M8 7h3v3H8zM13 7h3v3h-3zM8 13h3v3H8z" /><path d="M13 14l3 3M16 14l-3 3" /></>),
  maintenance: P(<><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z" /></>),
  index: P(<><path d="M3 3v18h18" /><path d="M7 15l3-3 3 2 5-6" /></>),
  privacy: P(<><path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z" /><rect x="9" y="11" width="6" height="5" rx="1" /><path d="M10 11V9.5a2 2 0 0 1 4 0V11" /></>),
  sync: P(<><path d="M4 12a8 8 0 0 1 14-5.3L20 9" /><path d="M20 4v5h-5" /><path d="M20 12a8 8 0 0 1-14 5.3L4 15" /><path d="M4 20v-5h5" /></>),
  settings: P(<><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.6 1.6 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.6 1.6 0 0 0-2.7 1.1V21a2 2 0 1 1-4 0v-.1a1.6 1.6 0 0 0-2.7-1.1l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1A1.6 1.6 0 0 0 3.6 15H3a2 2 0 1 1 0-4h.1a1.6 1.6 0 0 0 1.1-2.7l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1A1.6 1.6 0 0 0 9.6 4.6V4a2 2 0 1 1 4 0v.1a1.6 1.6 0 0 0 2.7 1.1l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.6 1.6 0 0 0 1.1 2.7H21a2 2 0 1 1 0 4h-.1a1.6 1.6 0 0 0-1.5 1z" /></>),
  team: P(<><circle cx="9" cy="8" r="3" /><path d="M3 20a6 6 0 0 1 12 0" /><circle cx="17" cy="9" r="2.5" /><path d="M16 14.5a5 5 0 0 1 5 5.5" /></>),
  key: P(<><circle cx="8" cy="15" r="4" /><path d="M11 12l9-9M17 6l3 3M15 8l2 2" /></>),
  billing: P(<><rect x="3" y="5" width="18" height="14" rx="1.5" /><path d="M3 10h18M7 15h4" /></>),
  audit: P(<><path d="M9 5H5v16h14V5h-4" /><rect x="9" y="3" width="6" height="4" rx="1" /><path d="M8 12h8M8 16h5" /></>),
  shield: P(<><path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z" /></>),
  field: P(<><rect x="6" y="2" width="12" height="20" rx="2" /><path d="M10 18h4" /><path d="M9 7h6M9 11h6" /></>),
  admin: P(<><path d="M12 2l3 6 6 .9-4.5 4.3 1 6.3L12 16.6 6.5 19.5l1-6.3L3 8.9 9 8z" /></>),
  menu: P(<><path d="M4 6h16M4 12h16M4 18h16" /></>),
  start: P(<><circle cx="12" cy="12" r="9" /><path d="M8 12l3 3 5-6" /></>),
};

export function Beacon({ size = 30 }: { size?: number }) {
  // the DataForge survey-beacon mark: a cadastral parcel with a beacon at one corner
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden>
      <path d="M4 9 L20 4 L28 18 L12 28 Z" fill="none" stroke="var(--ink)" strokeWidth="2" strokeLinejoin="round" />
      <path d="M12 28 L16 16 L28 18" fill="none" stroke="var(--verdigris)" strokeWidth="1.6" />
      <circle cx="16" cy="16" r="3.4" fill="var(--beacon)" stroke="var(--ink)" strokeWidth="1.4" />
    </svg>
  );
}
