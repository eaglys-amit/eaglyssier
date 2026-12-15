import { Link } from "react-router-dom";

import dossierMark from "@/assets/eaglyssier-mark.png";

/**
 * The product mark, and the way back to the front door. It sits at the far left
 * of the header on the workspace pages — the ones that carry no sidebar to
 * brand them.
 *
 * `compact` drops the wordmark, for the collapsed project sidebar's icon rail.
 */
export function BrandLink({ compact = false }: { compact?: boolean }) {
  return (
    <Link
      to="/"
      title={compact ? "Eaglyssier" : undefined}
      className="flex shrink-0 items-center gap-2 text-sm font-semibold tracking-tight transition-opacity hover:opacity-80"
    >
      <img src={dossierMark} alt="" className="size-8 shrink-0" />
      {compact ? <span className="sr-only">Eaglyssier</span> : "Eaglyssier"}
    </Link>
  );
}
