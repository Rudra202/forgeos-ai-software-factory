/**
 * The app's icon set: inline SVG, 16px by default, stroke = currentColor, always decorative (aria-hidden).
 * Give the surrounding button or link its own accessible name.
 */

import type { ReactNode } from 'react';

type IconProps = { className?: string };

function Svg({ children, className = 'h-4 w-4' }: { children: ReactNode; className?: string }) {
  return (
    <svg
      aria-hidden
      focusable="false"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`shrink-0 ${className}`}
    >
      {children}
    </svg>
  );
}

const make = (paths: ReactNode) =>
  function IconComponent({ className }: IconProps) {
    return <Svg className={className}>{paths}</Svg>;
  };

export const Icon = {
  Dashboard: make(
    <>
      <rect x="2" y="2" width="5" height="6" rx="1" />
      <rect x="9" y="2" width="5" height="3.5" rx="1" />
      <rect x="2" y="10" width="5" height="4" rx="1" />
      <rect x="9" y="7.5" width="5" height="6.5" rx="1" />
    </>,
  ),
  Builder: make(
    <>
      <path d="M8 2.5 9.3 6.7 13.5 8 9.3 9.3 8 13.5 6.7 9.3 2.5 8 6.7 6.7z" />
    </>,
  ),
  Agent: make(
    <>
      <rect x="3" y="5" width="10" height="8" rx="2" />
      <path d="M8 2.5V5M6 9h.01M10 9h.01M6.5 11h3" />
    </>,
  ),
  Workflow: make(
    <>
      <rect x="1.75" y="2" width="4.5" height="3.5" rx="1" />
      <rect x="9.75" y="10.5" width="4.5" height="3.5" rx="1" />
      <path d="M4 5.5v2.75a1 1 0 0 0 1 1h6a1 1 0 0 1 1 1v.25" />
    </>,
  ),
  Run: make(<path d="M5 3.5v9l7-4.5z" />),
  Menu: make(<path d="M2.5 4h11M2.5 8h11M2.5 12h11" />),
  Close: make(<path d="m4 4 8 8M12 4l-8 8" />),
  ChevronRight: make(<path d="m6 3.5 4.5 4.5L6 12.5" />),
  ChevronDown: make(<path d="m3.5 6 4.5 4.5L12.5 6" />),
  ArrowRight: make(<path d="M3 8h10M9 4l4 4-4 4" />),
  Check: make(<path d="m3.5 8.5 3 3 6-7" />),
  CheckCircle: make(
    <>
      <circle cx="8" cy="8" r="6.25" />
      <path d="m5.5 8.25 1.75 1.75 3.25-3.75" />
    </>,
  ),
  XCircle: make(
    <>
      <circle cx="8" cy="8" r="6.25" />
      <path d="m6 6 4 4M10 6l-4 4" />
    </>,
  ),
  Alert: make(
    <>
      <path d="M8 2 1.75 13.25h12.5z" />
      <path d="M8 6.5v3M8 11.5h.01" />
    </>,
  ),
  Info: make(
    <>
      <circle cx="8" cy="8" r="6.25" />
      <path d="M8 7.25v4M8 5h.01" />
    </>,
  ),
  Clock: make(
    <>
      <circle cx="8" cy="8" r="6.25" />
      <path d="M8 4.75V8l2.25 1.5" />
    </>,
  ),
  Pause: make(<path d="M6 3.5v9M10 3.5v9" />),
  Search: make(
    <>
      <circle cx="7" cy="7" r="4.25" />
      <path d="m10.25 10.25 3.25 3.25" />
    </>,
  ),
  Plus: make(<path d="M8 3v10M3 8h10" />),
  External: make(<path d="M9.5 2.5h4v4M13.5 2.5 8 8M12 9.5V13a.5.5 0 0 1-.5.5H3a.5.5 0 0 1-.5-.5V4.5A.5.5 0 0 1 3 4h3.5" />),
  Folder: make(<path d="M2 4.5A1.5 1.5 0 0 1 3.5 3h2.75l1.5 1.5h4.75A1.5 1.5 0 0 1 14 6v5.5a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 2 11.5z" />),
  Layers: make(
    <>
      <path d="m8 2 6 3.25L8 8.5 2 5.25z" />
      <path d="m2 8.25 6 3.25 6-3.25M2 11.25l6 3.25 6-3.25" />
    </>,
  ),
  Shield: make(
    <>
      <path d="M8 1.75 2.75 3.75v4c0 3 2.25 5.5 5.25 6.5 3-1 5.25-3.5 5.25-6.5v-4z" />
      <path d="m6 8 1.5 1.5L10.25 6.75" />
    </>,
  ),
  Refresh: make(<path d="M13.25 7.25A5.25 5.25 0 0 0 3.6 4.6L2.75 5.5M2.75 2.75V5.5H5.5M2.75 8.75a5.25 5.25 0 0 0 9.65 2.65l.85-.9M13.25 13.25V10.5H10.5" />),
  User: make(
    <>
      <circle cx="8" cy="5.5" r="2.75" />
      <path d="M2.75 13.5a5.25 5.25 0 0 1 10.5 0" />
    </>,
  ),
  Server: make(
    <>
      <rect x="2" y="2.5" width="12" height="4.5" rx="1" />
      <rect x="2" y="9" width="12" height="4.5" rx="1" />
      <path d="M4.5 4.75h.01M4.5 11.25h.01" />
    </>,
  ),
  Activity: make(<path d="M1.75 8h2.5l2-5 3.5 10 2-5h2.5" />),
  SignOut: make(<path d="M6 13.5H3.5a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1H6M10.5 11l3-3-3-3M13.5 8H6" />),
};

export type IconName = keyof typeof Icon;
