import type { ReactNode } from 'react';

/** Re-mounted on each builder navigation: a short fade-in (disabled under reduced motion). */
export default function BuilderTemplate({ children }: { children: ReactNode }) {
  return <div className="fb-motion motion-safe:animate-fb-fade-in">{children}</div>;
}
